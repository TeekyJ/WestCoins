"""Opportunity scoring: is this crafted flip actually worth listing?

The core observation (the whole point of WestCoins): the insta-sell price is
often set by a single high buy order, while real demand fills *sell orders*
at the much higher lowest-offer price. So we compare, per unit:

    margin = sell_order_price * (1 - bazaar_tax) - craft_cost(insta-buy mats)

...then discount by reality:
  * velocity   — how many units/day actually get insta-bought (demand);
  * inflation  — current price vs. a baseline median; spiked prices sell
                 slower and may never fill, so expected throughput is cut
                 by 1/inflation and safety is penalised;
  * depth      — sell volume already queued at/below the best offer;
  * margin sanity — absurd margins (>300%) usually mean a stale/dead price,
                 not free money, so safety is penalised;
  * capital    — expensive crafts lock up more coins per unit.

Expected profit/day assumes you list ``qty`` units (default 16, matching
typical craft batches) at the best offer (optionally 1 coin undercut to sit
at the front of the queue, which decays as others undercut you — modelled
as capturing at least 35% of daily demand share while undercutting).
"""

from __future__ import annotations

import math

from .models import BazaarProduct, Opportunity, VelocityInfo
from .recipes import CostEngine, RecipeBook

BAZAAR_TAX_RATE = 0.0125
FRONT_SHARE_WHILE_UNDERCUTTING = 0.35


def compute_safety(
    *,
    inflation: float,
    margin_pct: float,
    velocity_per_day: float | None,
    depth_ahead: int,
    craft_cost: float,
    sell_price: float,
    baseline_price: float | None,
) -> int:
    safety = 100.0
    if inflation > 1.25:
        safety -= min(40.0, 30.0 * (inflation - 1.25))
    if velocity_per_day is None:
        safety -= 15.0
    elif velocity_per_day < 10:
        safety -= 35.0
    elif velocity_per_day < 50:
        safety -= 20.0
    elif velocity_per_day < 200:
        safety -= 8.0
    if margin_pct > 10:
        safety -= 25.0
    elif margin_pct > 3:
        safety -= 12.0
    elif margin_pct > 1.5:
        safety -= 5.0
    if depth_ahead > 50_000:
        safety -= 15.0
    elif depth_ahead > 5_000:
        safety -= 7.0
    if craft_cost > 200_000_000:
        safety -= 18.0
    elif craft_cost > 50_000_000:
        safety -= 10.0
    elif craft_cost > 10_000_000:
        safety -= 4.0
    if baseline_price and baseline_price > 0 and sell_price < 0.7 * baseline_price:
        safety -= 10.0  # falling knife: price already collapsing vs baseline
    return max(0, min(100, int(round(safety))))


def evaluate_product(
    product: BazaarProduct,
    engine: CostEngine,
    book: RecipeBook,
    velocity: VelocityInfo,
    baseline_price: float | None,
    qty: int = 16,
    undercut: bool = True,
    compute_patient: bool = False,
) -> Opportunity | None:
    """Score one bazaar product. Returns None if not (profitably) craftable."""
    sell_price = product.insta_buy
    if sell_price <= 0:
        return None

    craft_cost = engine.craft_cost(product.item_id, "insta", qty)
    if not math.isfinite(craft_cost) or craft_cost <= 0:
        return None

    craft_patient = None
    if compute_patient:
        patient = engine.craft_cost(product.item_id, "patient", qty)
        craft_patient = patient if math.isfinite(patient) else None

    after_tax_sell = sell_price * (1.0 - BAZAAR_TAX_RATE)
    margin = after_tax_sell - craft_cost
    insta_margin = product.insta_sell * (1.0 - BAZAAR_TAX_RATE) - craft_cost
    margin_pct = margin / craft_cost if craft_cost > 0 else 0.0

    inflation = (sell_price / baseline_price) if baseline_price and baseline_price > 0 else 1.0
    v = velocity.per_day
    depth = product.depth_at_or_below_best()

    if v is not None and v > 0:
        matching_share = qty / (qty + depth) if depth > 0 else 1.0
        share = max(matching_share, FRONT_SHARE_WHILE_UNDERCUTTING) if undercut else matching_share
        inflation_factor = max(0.05, 1.0 / inflation) if inflation > 1 else 1.0
        daily_units = min(v, v * share * inflation_factor)
        days_to_clear = qty / daily_units if daily_units > 0 else None
        # Sustained units/day assuming you relist as batches fill (the normal
        # craft-flip loop). qty only drives days_to_clear + queue share.
        expected_units_day = daily_units
    else:
        daily_units = 0.0
        days_to_clear = None
        expected_units_day = 0.0

    expected_profit_day = max(0.0, margin) * expected_units_day

    safety = compute_safety(
        inflation=inflation,
        margin_pct=margin_pct,
        velocity_per_day=v,
        depth_ahead=depth,
        craft_cost=craft_cost,
        sell_price=sell_price,
        baseline_price=baseline_price,
    )

    confidence = 0.35
    if velocity.source == "coflnet":
        confidence = 0.85
    elif velocity.source == "bazaar-moving":
        confidence = 0.8
    elif velocity.source == "snapshot":
        confidence = 0.6
    if baseline_price:
        confidence = min(1.0, confidence + 0.15)

    score = expected_profit_day * (0.35 + 0.65 * safety / 100.0)

    return Opportunity(
        item_id=product.item_id,
        name=book.display_name(product.item_id),
        source="bazaar",
        craft_cost=craft_cost,
        craft_cost_patient=craft_patient,
        sell_price=sell_price,
        insta_sell_price=product.insta_sell,
        margin_unit=margin,
        margin_pct=margin_pct,
        insta_margin_unit=insta_margin,
        velocity_per_day=v,
        velocity_source=velocity.source,
        inflation=inflation,
        baseline_price=baseline_price,
        depth_ahead=depth,
        qty_assumed=qty,
        expected_units_day=expected_units_day,
        expected_profit_day=expected_profit_day,
        expected_profit_hour=expected_profit_day / 24.0,
        days_to_clear=days_to_clear,
        safety=safety,
        score=score,
        confidence=confidence,
    )


SORT_KEYS = {
    "best": lambda o: (-o.score, -o.margin_unit),
    "profit": lambda o: (-o.margin_unit, -o.score),
    "perday": lambda o: (-o.expected_profit_day, -o.margin_unit),
    "margin": lambda o: (-o.margin_pct, -o.margin_unit),
    "safety": lambda o: (-o.safety, -o.expected_profit_day),
    "velocity": lambda o: (-(o.velocity_per_day or -1), -o.margin_unit),
}


def evaluate_all(
    products: dict[str, BazaarProduct],
    engine: CostEngine,
    book: RecipeBook,
    velocity_map: dict[str, VelocityInfo],
    baseline_map: dict[str, float],
    qty: int = 16,
    undercut: bool = True,
    compute_patient: bool = False,
) -> list[Opportunity]:
    """Score every craftable bazaar product that has a recipe."""
    out: list[Opportunity] = []
    for item_id in book.recipes.keys():
        product = products.get(item_id)
        if product is None:
            continue
        velocity = velocity_map.get(item_id) or VelocityInfo(per_day=None, source="none")
        opp = evaluate_product(
            product,
            engine,
            book,
            velocity,
            baseline_map.get(item_id),
            qty=qty,
            undercut=undercut,
            compute_patient=compute_patient,
        )
        if opp is not None:
            out.append(opp)
    return out


def filter_opportunities(
    opps: list[Opportunity],
    *,
    min_margin_unit: float = 0.0,
    min_margin_pct: float = 0.0,
    min_velocity_per_day: float | None = None,
    max_craft_cost: float | None = None,
    min_safety: int = 0,
    text: str | None = None,
) -> list[Opportunity]:
    out = opps
    if min_margin_unit is not None:
        out = [o for o in out if o.margin_unit >= min_margin_unit]
    if min_margin_pct is not None:
        out = [o for o in out if o.margin_pct >= min_margin_pct]
    if min_velocity_per_day is not None:
        out = [o for o in out if o.velocity_per_day is not None and o.velocity_per_day >= min_velocity_per_day]
    if max_craft_cost is not None:
        out = [o for o in out if o.craft_cost <= max_craft_cost]
    if min_safety:
        out = [o for o in out if o.safety >= min_safety]
    if text:
        needle = text.lower()
        out = [o for o in out if needle in o.item_id.lower() or needle in o.name.lower()]
    return out


def sort_opportunities(opps: list[Opportunity], sort: str = "best") -> list[Opportunity]:
    key = SORT_KEYS.get(sort, SORT_KEYS["best"])
    return sorted(opps, key=key)
