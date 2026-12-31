# WestCoins

**SkyBlock sell-order crafted-flip scanner.**

Your existing flip mod finds items where *insta-buy materials → craft →
insta-sell* is profitable. WestCoins goes one step further: it finds items
where the **recipe cost is far below the price a sell order fills at** — the
cases where insta-selling leaves most of the money on the table because the
insta-sell price is often just one whale's buy order.

Example: crafting 16 of an item for 5m profit via insta-sell often means
selling **one** unit on a sell order (~4 catalyst coins more per unit) makes
the same money — while the other 15 ride along as extra profit, as long as
they actually sell through.

## Quick start

No dependencies — Python 3.10+ standard library only.

```bash
python3 -m westcoins scan                      # best-match ranking (default)
python3 -m westcoins scan --sort profit        # by margin per unit
python3 -m westcoins scan --min-margin 1000000 --min-velocity 100
python3 -m westcoins item ENCHANTED_POISONOUS_POTATO   # deep-dive one item
```

First run downloads the NEU recipe database once (cached in
`~/.cache/westcoins/`). Optionally `pip install -e .` to get the `westcoins`
console command.

## What it computes (per bazaar item)

| Field | Meaning |
|---|---|
| Craft/u | Cheapest way to *craft* one unit at batch size `--qty` (default 16): recipes are expanded recursively and each ingredient is priced for the units the batch consumes, by walking its order book (80 Flawed Sapphire = the cheapest 80 offers, not the single best offer). `/westcoins item` also shows the 1-unit craft and a buy-every-ingredient cost (also `--patient-costs` for buy-order ingredient prices) |
| SellOrd | Lowest sell offer — the price your sell order fills at |
| Margin/u | `SellOrd × (1 − 1.25% bazaar tax) − Craft` |
| Buys/day | Estimated insta-buys/day (demand). Coflnet weekly insta-buys ÷ 7, else Hypixel `buyMovingWeek` ÷ 7, else snapshot-based lower bound, else `—` |
| Infl | Current price ÷ baseline (median of past snapshots, else Coflnet long-run average). >1.25× = spiked, likely won't sell through |
| Exp/day | Margin × expected units/day, adjusted for velocity, queue depth and inflation. Assumes you relist as batches fill |
| Clear | Days to sell one batch of `--qty` (default 16) at that rate |
| Safe | 0–100 safety score: penalises price spikes, low/unknown velocity, absurd (>300%) margins that usually mean dead prices, huge order-book queues, big capital lockup, collapsing prices |
| Score | Best-match composite: `Exp/day × (0.35 + 0.65·Safe/100)` |

**Sorts:** `best` (composite), `profit` (margin/unit), `perday` (expected
profit/day), `margin` (margin %), `safety`, `velocity`.

**Filters:** `--min-margin`, `--min-margin-pct`, `--min-velocity`,
`--max-cost`, `--min-safety`, `--search`.

Items with no velocity data get Exp/day = 0 and rank last under `best` on
purpose: a fat margin nobody buys is a time trap. Run with `--watch` and
WestCoins accumulates order-book snapshots every `--interval-minutes`,
which over time yields its own velocity estimates and price baselines
(no external service needed) — improving rankings the longer it runs.

## Commands

```bash
westcoins scan [options]        # ranked opportunities (bazaar by default)
westcoins scan --source ah --items ENCHANTED_...,PET_...   # experimental AH checks
westcoins scan --watch --interval-minutes 30               # accumulating scanner
westcoins scan --json out.json --csv out.csv               # machine-readable export
westcoins item <ITEM_ID>        # order books, recipe cost breakdown, margins, velocity
```

Useful flags: `--qty 16`, `--no-undercut` (assume matching best offer instead
of sitting 1 coin under it), `--enrich-limit 300` (more items get Coflnet
velocity data; each is one cached HTTP fetch), `--no-coflnet`,
`--bazaar-json file.json --neu-dir path/to/NEU-REPO` (fully offline mode).

## Data sources (all public/free)

- **Hypixel API** — live bazaar order books (`/v2/skyblock/bazaar`, no key).
  Prices come from the best level of each side: `buy_summary` is sell offers
  (lowest = **insta-buy** price, what we list at and what crafting ingredients
  cost), `sell_summary` is buy orders (highest = **insta-sell** price). The
  `quick_status` fields are weighted averages, so they are only a fallback.
  `quick_status.buy*` is the offer side (`buyVolume` = queue ahead of a listing,
  `buyMovingWeek` = insta-buys over 7 days); `quick_status.sell*` is the bid side.
- **NEU-REPO (GitHub)** — item recipes + names; downloaded once, cached.
- **Coflnet** — real weekly insta-buy volumes scraped from item pages,
  cached 6h on disk. Only the top-margin shortlist is fetched per scan.
- **Local snapshots** — every scan stores order-book state (`snapshots-v2.jsonl`;
  the older `snapshots.jsonl` had the sides swapped and is ignored); diffs between
  snapshots estimate true throughput and price baselines.

## Minecraft mod (Fabric)

The same engine ported to Java (`src/main/java/com/westcoins/`): MC 26.2,
loader 0.19.5, fabric-api 0.161.2+26.2, Java 25. In-game commands:

- `/westcoins` — opens the **GUI**: scan button, sort buttons
  (Best/Profit/day/Margin/Safety/Buys), safety filter, live search box,
  scrollable table (wheel or ↑/↓), click a row for the detail block.
  Sorting/searching/filtering is instant and local; only **Scan** refetches.
- `/westcoins scan [sort] [key=value...]` — same scan printed into chat.
  Sorts: `best profit perday margin safety velocity`. Filters:
  `min-margin=1m` `min-margin-pct=0.25` `min-velocity=100` `max-cost=50m`
  `min-safety=60` `qty=16` `limit=15` `search=text` `no-undercut`.
- `/westcoins item <ITEM_ID>` — order book, cheapest craft, margins,
  velocity, inflation for one item.
- `/westcoins help` — cheat sheet.

**Getting the jar:** every push/PR runs `.github/workflows/build.yml`
("Build Mod") which compiles the mod and uploads it as the **`westcoins-mod`**
artifact. Download it from the run page (PR → Checks → run → Artifacts) —
artifacts expire after 90 days. Local builds: `bash build.sh` (downloads a
private JDK 25 + Gradle into `.tools/`), jar lands in `build/libs/`.

On **each scan the mod fetches prices live** (Hypixel bazaar API) — nothing
price-related is baked into the jar. Only the NEU recipe database (zip) and
Coflnet weekly volumes (6h cache) are stored, in `<gameDir>/westcoins/`,
alongside the snapshot history that powers velocity/inflation estimates.

## Roadmap

- Fabric mod HUD summary (top flip pinned in-game) — engine is ready; needs
  a HUD widget on top of the chat commands above.
- Full AH scanning (currently `--source ah` checks an explicit item list
  against Coflnet average prices — experimental).
- Time-of-day demand profiles from accumulated snapshot history.
- Buy-order ("patient") crafting plans as a first-class sort.

## Research notes

`PASSIVE-RESEARCH-V2.md` and `GREENHOUSE-RESEARCH.md` document the
brainstorming that led here (passive-method candidates investigated and
killed with live prices, Dec 30 2026).

---

*Prices move. Rankings are estimates from public data — verify an item with
`westcoins item <ID>` before committing capital. Not financial advice; it's
block game shopping.*
