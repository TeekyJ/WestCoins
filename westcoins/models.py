"""Shared data structures for WestCoins."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class BazaarProduct:
    """One product from the Hypixel bazaar API order books."""

    item_id: str
    insta_buy: float  # lowest sell offer — what you pay to insta-buy / get if a sell order fills at best offer
    insta_sell: float  # highest buy order — what you get insta-selling
    sell_volume: int = 0  # total quantity across all sell offers
    buy_volume: int = 0  # total quantity across all buy orders
    sell_orders: int = 0
    buy_orders: int = 0
    # (price, amount) pairs, best first
    sell_book: list[tuple[float, int]] = field(default_factory=list)
    buy_book: list[tuple[float, int]] = field(default_factory=list)

    def depth_at_or_below_best(self) -> int:
        """Quantity sitting in sell offers at or below the insta-buy price.

        That's the queue ahead of (and tied with) a sell order placed at the
        current best offer.
        """
        if not self.sell_book or self.insta_buy <= 0:
            return self.sell_volume
        return sum(amount for price, amount in self.sell_book if price <= self.insta_buy)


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
