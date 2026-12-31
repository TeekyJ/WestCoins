"""Shared data structures for WestCoins."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class BazaarProduct:
    """One product from the Hypixel bazaar API order books."""

    item_id: str
    insta_buy: float  # quick_status.sellPrice — authoritative insta-buy price
    insta_sell: float  # quick_status.buyPrice — authoritative insta-sell price
    sell_volume: int = 0  # open sell depth (quick_status.sellVolume)
    buy_volume: int = 0  # open buy depth (quick_status.buyVolume)
    sell_orders: int = 0
    buy_orders: int = 0
    sell_moving_week: float = 0.0  # real 7-day sell throughput (quick_status)
    buy_moving_week: float = 0.0  # real 7-day buy throughput (quick_status)
    # (price, amount) pairs (display only; summaries contain stale dust levels)
    sell_book: list[tuple[float, int]] = field(default_factory=list)
    buy_book: list[tuple[float, int]] = field(default_factory=list)

    def depth_at_or_below_best(self) -> int:
        """Queue depth: quick_status.sellVolume is the official open sell depth.

        The sell_summary book also contains stale dust orders (e.g. 256 units
        at 0.1 coins) that poison a naive sum, so prefer the official number.
        """
        return self.sell_volume


@dataclass
class Recipe:
    """A single crafting recipe (output item + aggregated ingredients)."""

    output_id: str
    output_count: int
    ingredients: list[tuple[str, int]]  # (item_id, count)


@dataclass
class VelocityInfo:
    """Estimated insta-buy throughput for one item."""

    per_day: float | None  # estimated insta-buys per day
    source: str = "none"  # coflnet | snapshot | none
    weekly_insta_buys: float | None = None
    weekly_insta_sells: float | None = None


@dataclass
class Opportunity:
    """A scored bazaar (or AH) crafted-flip candidate."""

    item_id: str
    name: str
    source: str  # bazaar | ah
    craft_cost: float  # insta-buy materials, per unit produced
    craft_cost_patient: float | None  # buy-order materials, per unit (optional)
    sell_price: float  # price a sell order / BIN would fill at
    insta_sell_price: float  # instant-exit price (bazaar) or 0 for AH
    margin_unit: float  # after bazaar tax (bazaar) — sell-order route
    margin_pct: float  # margin / craft cost
    insta_margin_unit: float  # instant-exit route, after tax
    velocity_per_day: float | None
    velocity_source: str = "none"
    inflation: float = 1.0  # sell_price / baseline median price (>1 = spiked)
    baseline_price: float | None = None
    depth_ahead: int = 0  # sell volume at/below your price
    qty_assumed: int = 16
    expected_units_day: float = 0.0
    expected_profit_day: float = 0.0
    expected_profit_hour: float = 0.0
    days_to_clear: float | None = None
    safety: int = 0  # 0..100
    score: float = 0.0  # best-match composite
    confidence: float = 1.0  # 0..1 data confidence

    @property
    def capital(self) -> float:
        return self.craft_cost * self.qty_assumed
