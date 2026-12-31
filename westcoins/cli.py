"""WestCoins CLI.

    python3 -m westcoins scan [--sort best|profit|perday|margin|safety|velocity]
                               [--min-margin 100000] [--min-velocity 100]
                               [--max-cost 50000000] [--min-safety 60]
                               [--qty 16] [--no-undercut] [--patient-costs]
                               [--source bazaar|ah] [--items ID,ID,...]
                               [--limit 25] [--json out.json] [--csv out.csv]
                               [--watch --interval-minutes 30]
    python3 -m westcoins item ENCHANTED_POISONOUS_POTATO

Data sources (all public/free):
  * Hypixel bazaar API      — live order-book prices
  * NEU repo (GitHub)       — recipes + item names (downloaded once, cached)
  * Coflnet item pages      — weekly insta-buy volumes (scraped, cached 6h)
  * local snapshots         — past order books, for velocity + price baselines
                              (improves the longer you run --watch)
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import re
import sys
import time
from dataclasses import asdict
from pathlib import Path

from . import __version__
from .models import BazaarProduct, Opportunity, VelocityInfo
from .providers import hypixel as hypixel_provider
from .providers.coflnet import CoflnetProvider
from .providers.snapshots import SnapshotStore
from .recipes import CostEngine, RecipeBook
from .scoring import (
    SORT_KEYS,
    compute_safety,
    evaluate_all,
    filter_opportunities,
    sort_opportunities,
)


# --------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------

def default_cache_dir() -> Path:
    xdg = os.environ.get("XDG_CACHE_HOME")
    base = Path(xdg) if xdg else Path.home() / ".cache"
    return base / "westcoins"


def fmt_coins(x: float) -> str:
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return "—"
    sign = "-" if x < 0 else ""
    ax = abs(x)
    if ax >= 1_000_000_000:
        return f"{sign}{ax / 1e9:.2f}b"
    if ax >= 1_000_000:
        return f"{sign}{ax / 1e6:.2f}m" if ax < 10_000_000 else f"{sign}{ax / 1e6:.1f}m"
    if ax >= 1_000:
        return f"{sign}{ax / 1e3:.1f}k"
    return f"{sign}{ax:,.0f}"


def fmt_int(x: float | None) -> str:
    if x is None:
        return "—"
    return f"{x:,.0f}"


def eprint(*args):
    print(*args, file=sys.stderr)


# --------------------------------------------------------------------------
# context loading (shared by scan/item)
# --------------------------------------------------------------------------

class Context:
    def __init__(self, ns: argparse.Namespace):
        self.ns = ns
        self.cache_dir = Path(ns.cache_dir) if ns.cache_dir else default_cache_dir()
        self.cache_dir.mkdir(parents=True, exist_ok=True)

        # --- bazaar products ---
        if ns.bazaar_json:
            payload = json.loads(Path(ns.bazaar_json).read_text(encoding="utf-8"))
            self.products = hypixel_provider.parse_bazaar_payload(payload)
        else:
            self.products = hypixel_provider.fetch_bazaar_products()

        # --- recipe book ---
        if ns.neu_dir:
            self.book = RecipeBook.from_directory(Path(ns.neu_dir))
        else:
            self.book = RecipeBook.download(self.cache_dir)

        # --- display names (best effort) ---
        if not ns.bazaar_json and not ns.no_names:
            try:
                names = hypixel_provider.fetch_item_names()
                for item_id, display in names.items():
                    self.book.names.setdefault(item_id, display)
            except Exception:
                pass  # names are cosmetic; NEU names already cover most items

        # --- price maps for the cost engine ---
        insta_map = {i: p.insta_buy for i, p in self.products.items() if p.insta_buy > 0}
        patient_map = {i: p.insta_sell for i, p in self.products.items() if p.insta_sell > 0}
        self.engine = CostEngine(
            self.book,
            {"insta": insta_map, "patient": patient_map},
            npc_buy=self.book.npc_buy or None,
        )

        # --- snapshots ---
        self.store = None if ns.no_snapshots else SnapshotStore(self.cache_dir)
        self.snapshot_rows = self.store.load() if self.store else []

        # --- coflnet (lazy) ---
        self._coflnet: CoflnetProvider | None = None

    @property
    def coflnet(self) -> CoflnetProvider:
        if self._coflnet is None:
            self._coflnet = CoflnetProvider(
                self.cache_dir, use_cache=not self.ns.no_cache
            )
        return self._coflnet

    # -- velocity / baseline resolution -------------------------------------
    def resolve_velocity_baseline(
        self, item_id: str, allow_network: bool, cofl_stats: dict | None = None
    ) -> tuple[VelocityInfo, float | None]:
        velocity = VelocityInfo(per_day=None, source="none")
        baseline = None

        if allow_network and not self.ns.no_coflnet:
            stats = cofl_stats if cofl_stats is not None else self.coflnet.get_stats(item_id)
            if stats:
                if stats.get("weekly_insta_buys") is not None:
                    velocity = VelocityInfo(
                        per_day=stats["weekly_insta_buys"] / 7.0,
                        source="coflnet",
                        weekly_insta_buys=stats["weekly_insta_buys"],
                        weekly_insta_sells=stats.get("weekly_insta_sells"),
                    )
                # Coflnet "Avg Buy Price" is the offer-side average, the same side
                # as insta_buy, so it is the right inflation baseline.
                baseline = stats.get("avg_buy_price")

        if velocity.per_day is None and self.products:
            # Hypixel quick_status buyMovingWeek = units bought instantly, 7 days.
            prod = self.products.get(item_id)
            if prod is not None and prod.insta_buys_week > 0:
                velocity = VelocityInfo(
                    per_day=prod.insta_buys_week / 7.0,
                    source="bazaar-moving",
                )

        if velocity.per_day is None and self.store is not None:
            snap_v = self.store.velocity_estimate(item_id, self.snapshot_rows)
            if snap_v.per_day is not None:
                velocity = snap_v

        if self.store is not None:
            snap_b = self.store.price_baseline(item_id, self.snapshot_rows)
            if snap_b:
                baseline = snap_b  # recent-regime median beats long-run average

        return velocity, baseline


# --------------------------------------------------------------------------
# scan
# --------------------------------------------------------------------------

def run_scan_once(ctx: Context) -> list[Opportunity]:
    ns = ctx.ns

    if ns.source == "ah":
        return run_ah_scan(ctx)

    # 1) margin pre-filter without velocity (local maths only)
    prelim = evaluate_all(
        ctx.products, ctx.engine, ctx.book, {}, {},
        qty=ns.qty, undercut=not ns.no_undercut, compute_patient=False,
    )
    prelim = filter_opportunities(
        prelim,
        min_margin_unit=ns.min_margin,
        min_margin_pct=ns.min_margin_pct,
        max_craft_cost=ns.max_cost,
    )
    prelim.sort(key=lambda o: -o.margin_unit)
    shortlist = prelim[: ns.enrich_limit]

    # 2) enrich shortlist with velocity + baselines
    velocity_map: dict[str, VelocityInfo] = {}
    baseline_map: dict[str, float] = {}
    for idx, opp in enumerate(shortlist, 1):
        if idx % 25 == 0:
            eprint(f"  enriching {idx}/{len(shortlist)}…")
        velocity, baseline = ctx.resolve_velocity_baseline(opp.item_id, allow_network=True)
        velocity_map[opp.item_id] = velocity
        if baseline:
            baseline_map[opp.item_id] = baseline

    # 3) full evaluation with enrichment
    opps = evaluate_all(
        ctx.products, ctx.engine, ctx.book, velocity_map, baseline_map,
        qty=ns.qty, undercut=not ns.no_undercut, compute_patient=ns.patient_costs,
    )
    opps = filter_opportunities(
        opps,
        min_margin_unit=ns.min_margin,
        min_margin_pct=ns.min_margin_pct,
        min_velocity_per_day=ns.min_velocity,
        max_craft_cost=ns.max_cost,
        min_safety=ns.min_safety,
        text=ns.search,
    )
    opps = sort_opportunities(opps, ns.sort)

    # 4) persist snapshot for future velocity/baseline estimation
    if ctx.store is not None:
        ctx.store.append(ctx.products)
        ctx.snapshot_rows = ctx.store.load()

    eprint(
        f"Bazaar prices fetched live · {len(ctx.products):,} products · "
        f"{time.strftime('%H:%M:%S')}"
    )
    return opps


_RE_AH_AVG = re.compile(r"Avg Price:\s*([\d,]+(?:\.\d+)?)")


def run_ah_scan(ctx: Context) -> list[Opportunity]:
    """Experimental AH mode: craft cost vs. Coflnet AH average price.

    Requires explicit --items (the AH universe is too large to scan blind;
    this checks your shortlist). No bazaar tax applies; AH fees ignored.
    """
    ns = ctx.ns
    item_ids: list[str] = []
    if ns.items:
        item_ids += [s.strip() for s in ns.items.split(",") if s.strip()]
    if ns.items_file:
        for line in Path(ns.items_file).read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                item_ids.append(line)
    if not item_ids:
        raise SystemExit("--source ah requires --items ID,ID,... or --items-file PATH")

    out: list[Opportunity] = []
    for item_id in item_ids:
        craft = ctx.engine.craft_cost(item_id, "insta")
        if not math.isfinite(craft):
            continue
        stats = None if ns.no_coflnet else ctx.coflnet.get_stats(item_id)
        sell_price = None
        velocity_day = None
        if stats:
            sell_price = stats.get("avg_sell_price")
            velocity_day = (
                stats["ah_sales_per_day"] if stats.get("ah_sales_per_day") else None
            )
        if sell_price is None and not ns.no_coflnet:
            text = ctx.coflnet.fetch_item_page_text(item_id) or ""
            m = _RE_AH_AVG.search(text)
            if m:
                try:
                    sell_price = float(m.group(1).replace(",", ""))
                except ValueError:
                    sell_price = None
        if not sell_price:
            continue
        margin = sell_price - craft
        exp_units = min(velocity_day or 0.0, float(ns.qty))
        safety = compute_safety(
            inflation=1.0,
            margin_pct=margin / craft if craft else 0.0,
            velocity_per_day=velocity_day,
            depth_ahead=0,
            craft_cost=craft,
            sell_price=sell_price,
            baseline_price=None,
        )
        out.append(
            Opportunity(
                item_id=item_id,
                name=ctx.book.display_name(item_id),
                source="ah",
                craft_cost=craft,
                craft_cost_patient=None,
                sell_price=sell_price,
                insta_sell_price=0.0,
                margin_unit=margin,
                margin_pct=margin / craft if craft else 0.0,
                insta_margin_unit=margin,
                velocity_per_day=velocity_day,
                velocity_source="coflnet" if velocity_day else "none",
                inflation=1.0,
                baseline_price=None,
                depth_ahead=0,
                qty_assumed=ns.qty,
                expected_units_day=exp_units,
                expected_profit_day=max(0.0, margin) * exp_units,
                expected_profit_hour=max(0.0, margin) * exp_units / 24.0,
                days_to_clear=(ns.qty / exp_units if exp_units > 0 else None),
                safety=safety,
                score=max(0.0, margin) * exp_units * (0.35 + 0.65 * safety / 100.0),
                confidence=0.4,
            )
        )

    out = filter_opportunities(
        out,
        min_margin_unit=ns.min_margin,
        min_margin_pct=ns.min_margin_pct,
        min_velocity_per_day=ns.min_velocity,
        max_craft_cost=ns.max_cost,
        min_safety=ns.min_safety,
        text=ns.search,
    )
    return sort_opportunities(out, ns.sort)


# --------------------------------------------------------------------------
# output
# --------------------------------------------------------------------------

def print_table(opps: list[Opportunity], limit: int) -> None:
    shown = opps[:limit]
    if not shown:
        print("No opportunities match the filters.")
        print("Try lowering --min-margin, or run with --watch to accumulate velocity data.")
        return
    headers = [
        "Item", "Craft/u", "SellOrd", "Margin/u", "Margin%", "Buys/day",
        "Infl", "Exp/day", "Clear", "Safe", "Score",
    ]
    rows = []
    for o in shown:
        rows.append([
            o.name[:32],
            fmt_coins(o.craft_cost),
            fmt_coins(o.sell_price),
            fmt_coins(o.margin_unit),
            f"{o.margin_pct * 100:.0f}%",
            fmt_int(o.velocity_per_day),
            f"{o.inflation:.2f}x" if o.inflation != 1.0 else "—",
            fmt_coins(o.expected_profit_day),
            f"{o.days_to_clear:.1f}d" if o.days_to_clear else "—",
            str(o.safety),
            fmt_coins(o.score),
        ])
    widths = [max(len(h), *(len(r[i]) for r in rows)) for i, h in enumerate(headers)]
    def render(cells):
        return "  ".join(c.ljust(w) for c, w in zip(cells, widths))
    print(render(headers))
    print("  ".join("-" * w for w in widths))
    for r in rows:
        print(render(r))
    print(
        f"\n{len(shown)} shown of {len(opps)} matches. "
        "Exp/day = margin × expected units/day (batch of qty, velocity- and "
        "inflation-adjusted). '—' velocity = no Coflnet/snapshot data yet; "
        "those rank last under --sort best by design."
    )


def export_json(opps: list[Opportunity], path: Path, limit: int) -> None:
    data = [asdict(o) for o in opps[:limit]]
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    eprint(f"Wrote {len(data)} opportunities to {path}")


def export_csv(opps: list[Opportunity], path: Path, limit: int) -> None:
    rows = [asdict(o) for o in opps[:limit]]
    if not rows:
        eprint("Nothing to export.")
        return
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    eprint(f"Wrote {len(rows)} opportunities to {path}")


# --------------------------------------------------------------------------
# item detail
# --------------------------------------------------------------------------

def run_item(ctx: Context, item_id: str, qty: int) -> int:
    product: BazaarProduct | None = ctx.products.get(item_id)
    name = ctx.book.display_name(item_id)
    print(f"{name}  [{item_id}]")
    if product is None:
        print("  Not currently listed on the bazaar API.")
    else:
        print(f"  Insta-buy (lowest sell offer): {fmt_coins(product.insta_buy)}")
        print(f"  Insta-sell (highest buy order): {fmt_coins(product.insta_sell)}")
        print(f"  Open sell offers: {product.offer_volume:,} units  buy orders: {product.bid_volume:,} units")
        print("  Top sell offers:", ", ".join(f"{fmt_coins(p)}×{a}" for p, a in product.offer_book[:5]) or "—")
        print("  Top buy orders:  ", ", ".join(f"{fmt_coins(p)}×{a}" for p, a in product.bid_book[:5]) or "—")

    recipes = ctx.book.recipes.get(item_id, [])
    if not recipes:
        print("  No crafting recipe in NEU data (dropped/bought item).")
        return 0

    insta_map = {i: p.insta_buy for i, p in ctx.products.items() if p.insta_buy > 0}
    best_recipe, best_cost = None, math.inf
    for recipe in recipes:
        total, ok = 0.0, True
        for ing_id, count in recipe.ingredients:
            c = ctx.engine.unit_cost(ing_id, "insta")
            if not math.isfinite(c):
                ok = False
                break
            total += c * count
        if ok and total / recipe.output_count < best_cost:
            best_cost, best_recipe = total / recipe.output_count, recipe
    if best_recipe is None:
        print("  Recipe exists but ingredients lack bazaar prices right now.")
        return 0

    print(f"  Cheapest craft (insta-buy materials): {fmt_coins(best_cost)}/unit"
          f"  (output ×{best_recipe.output_count})")
    for ing_id, count in best_recipe.ingredients:
        unit = ctx.engine.unit_cost(ing_id, "insta")
        ing_name = ctx.book.display_name(ing_id)
        price_txt = fmt_coins(unit) if math.isfinite(unit) else "no price"
        print(f"    {count:>5}× {ing_name} [{ing_id}] @ {price_txt}")

    if product is not None and product.insta_buy > 0:
        velocity, baseline = ctx.resolve_velocity_baseline(item_id, allow_network=True)
        tax = 0.0125
        sell_margin = product.insta_buy * (1 - tax) - best_cost
        insta_margin = product.insta_sell * (1 - tax) - best_cost
        print(f"  Sell-order margin/unit: {fmt_coins(sell_margin)}"
              f"  (vs insta-sell margin {fmt_coins(insta_margin)})")
        print(f"  Velocity: {fmt_int(velocity.per_day)}/day ({velocity.source})")
        if baseline:
            print(f"  Baseline median: {fmt_coins(baseline)}  inflation: "
                  f"{product.insta_buy / baseline:.2f}x")
        _ = (insta_map, qty)  # reserved for future batch maths
    return 0


# --------------------------------------------------------------------------
# argument wiring
# --------------------------------------------------------------------------

def add_common_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--cache-dir", default=None, help="cache/snapshot dir (default: ~/.cache/westcoins)")
    p.add_argument("--bazaar-json", default=None, help="load bazaar API JSON from a file instead of the network (offline mode)")
    p.add_argument("--neu-dir", default=None, help="use a local NEU-REPO checkout's items/ dir instead of downloading")
    p.add_argument("--no-coflnet", action="store_true", help="skip Coflnet enrichment (snapshot velocity only)")
    p.add_argument("--no-cache", action="store_true", help="ignore cached Coflnet responses")
    p.add_argument("--no-snapshots", action="store_true", help="don't read/write local snapshots")
    p.add_argument("--no-names", action="store_true", help="skip fetching display names from the Hypixel items API")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="westcoins",
        description="SkyBlock sell-order crafted-flip scanner (WestCoins).",
    )
    parser.add_argument("--version", action="version", version=f"WestCoins {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    scan = sub.add_parser("scan", help="rank crafted-flip opportunities")
    add_common_args(scan)
    scan.add_argument("--source", choices=["bazaar", "ah"], default="bazaar")
    scan.add_argument("--items", default=None, help="AH mode: comma-separated item ids to check")
    scan.add_argument("--items-file", default=None, help="AH mode: file with one item id per line")
    scan.add_argument("--sort", choices=list(SORT_KEYS.keys()), default="best",
                      help="best = velocity/safety-adjusted expected profit (default)")
    scan.add_argument("--min-margin", type=float, default=0.0, help="min sell-order margin per unit (coins)")
    scan.add_argument("--min-margin-pct", type=float, default=0.0, help="min margin as fraction of craft cost (e.g. 0.25 = 25%%)")
    scan.add_argument("--min-velocity", type=float, default=None, help="min insta-buys/day (drops unknown-velocity items)")
    scan.add_argument("--max-cost", type=float, default=None, help="max craft cost per unit (capital filter)")
    scan.add_argument("--min-safety", type=int, default=0, help="min safety score 0..100")
    scan.add_argument("--search", default=None, help="only items whose id/name contains this text")
    scan.add_argument("--qty", type=int, default=16, help="assumed craft batch size (default 16)")
    scan.add_argument("--no-undercut", action="store_true", help="assume matching the best offer instead of undercutting by 1")
    scan.add_argument("--patient-costs", action="store_true", help="also compute craft cost using buy-order ingredient prices")
    scan.add_argument("--enrich-limit", type=int, default=150,
                      help="how many top-margin items to enrich with Coflnet velocity (default 150)")
    scan.add_argument("--limit", type=int, default=25, help="rows to print (default 25)")
    scan.add_argument("--json", dest="json_out", default=None, help="export JSON to this path")
    scan.add_argument("--csv", dest="csv_out", default=None, help="export CSV to this path")
    scan.add_argument("--watch", action="store_true", help="repeat the scan on an interval, accumulating snapshot velocity data")
    scan.add_argument("--interval-minutes", type=float, default=30.0)
    scan.add_argument("--iterations", type=int, default=0, help="watch iterations (0 = forever)")

    item = sub.add_parser("item", help="detail one item: books, recipe costs, margins, velocity")
    add_common_args(item)
    item.add_argument("item_id")
    item.add_argument("--qty", type=int, default=16)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    ns = parser.parse_args(argv)
    # attrs used by Context but only defined on subparsers
    for attr, default in [
        ("bazaar_json", None), ("neu_dir", None), ("no_coflnet", False),
        ("no_cache", False), ("no_snapshots", False), ("no_names", False),
        ("cache_dir", None),
    ]:
        if not hasattr(ns, attr):
            setattr(ns, attr, default)

    try:
        ctx = Context(ns)
    except Exception as exc:  # network/file problems should be loud but tidy
        eprint(f"Error loading data: {exc}")
        return 2

    if ns.command == "item":
        return run_item(ctx, ns.item_id.upper(), ns.qty)

    # scan
    iteration = 0
    while True:
        iteration += 1
        if ns.watch and iteration > 1:
            eprint(f"— iteration {iteration} —")
        opps = run_scan_once(ctx)
        if not ns.watch:
            break
        print_table(opps, ns.limit)
        if ns.json_out:
            export_json(opps, Path(ns.json_out), ns.limit)
        if ns.csv_out:
            export_csv(opps, Path(ns.csv_out), ns.limit)
        if ns.iterations and iteration >= ns.iterations:
            break
        try:
            time.sleep(max(1.0, ns.interval_minutes * 60))
        except KeyboardInterrupt:
            eprint("\nStopped.")
            break
        # refresh prices each iteration; book/names stay cached
        try:
            if not ns.bazaar_json:
                ctx.products = hypixel_provider.fetch_bazaar_products()
                ctx.engine = CostEngine(
                    ctx.book,
                    {
                        "insta": {i: p.insta_buy for i, p in ctx.products.items() if p.insta_buy > 0},
                        "patient": {i: p.insta_sell for i, p in ctx.products.items() if p.insta_sell > 0},
                    },
                    npc_buy=ctx.book.npc_buy or None,
                )
        except Exception as exc:
            eprint(f"Refresh failed ({exc}); continuing with stale prices.")

    if not ns.watch:
        print_table(opps, ns.limit)
        if ns.json_out:
            export_json(opps, Path(ns.json_out), ns.limit)
        if ns.csv_out:
            export_csv(opps, Path(ns.csv_out), ns.limit)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
