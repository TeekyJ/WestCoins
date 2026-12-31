"""Shared data structures for WestCoins."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class BazaarProduct:
    """One product from the Hypixel bazaar API order books.

    Naming follows what a taker does, matching Hypixel's ``buy_summary`` /
    ``sell_summary`` and the in-game Bazaar:

    * ``buy_summary``  = sell offers  (what an instant *buy* pays, lowest first)
    * ``sell_summary`` = buy orders   (what an instant *sell* receives, highest first)
    * ``quick_status.buy*``  describes the offer side  (buyPrice, buyVolume, buyMovingWeek…)
    * ``quick_status.sell*`` describes the bid side    (sellPrice, sellVolume, sellMovingWeek…)
    """

    item_id: str
    # Best level of each side. insta_buy is the lowest sell offer, insta_sell
    # the highest buy order. A live book never has a bid above an offer.
    insta_buy: float
    insta_sell: float
    offer_volume: int = 0  # units in open sell offers (quick_status.buyVolume)
    bid_volume: int = 0  # units in open buy orders (quick_status.sellVolume)
    offer_orders: int = 0
    bid_orders: int = 0
    insta_buys_week: float = 0.0  # units bought instantly over 7 days (quick_status.buyMovingWeek)
    insta_sells_week: float = 0.0  # units sold instantly over 7 days (quick_status.sellMovingWeek)
    # (price, amount) pairs, display + fallback only
    offer_book: list[tuple[float, int]] = field(default_factory=list)  # cheapest first
    bid_book: list[tuple[float, int]] = field(default_factory=list)  # highest first

    def depth_at_or_below_best(self) -> int:
        """Queue ahead of a new sell offer: units already in open sell offers.

        quick_status.buyVolume is the official total for the offer side.
        """
        return self.offer_volume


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
