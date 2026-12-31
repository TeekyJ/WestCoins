"""Hypixel official API provider (bazaar order books).

Endpoint: https://api.hypixel.net/v2/skyblock/bazaar  (public, no key needed)

Side semantics (checked against live payloads and against Coflnet's
"Buy information" / "Sell information" blocks for the same items):

  buy_summary   = sell offers. Lowest first. The cheapest one is what an
                  instant buy pays -> ``insta_buy`` (the price we list at).
  sell_summary  = buy orders.  Highest first. The best one is what an
                  instant sell receives -> ``insta_sell``.
  quick_status.buy*  -> offer side  (buyPrice, buyVolume, buyOrders,
                        buyMovingWeek = units bought instantly, 7 days)
  quick_status.sell* -> bid side    (sellPrice, sellVolume, sellOrders,
                        sellMovingWeek = units sold instantly, 7 days)

quick_status.buyPrice / sellPrice are volume-weighted averages over the top
of the book, not the best price, so we read the best level of each summary
and fall back to quick_status only when a summary is empty.
"""

from __future__ import annotations

import json
import urllib.request

from ..models import BazaarProduct

BAZAAR_URL = "https://api.hypixel.net/v2/skyblock/bazaar"
ITEMS_URL = "https://api.hypixel.net/v2/resources/skyblock/items"
USER_AGENT = "WestCoins/0.1 (skyblock bazaar scanner)"


def _get_json(url: str, timeout: float = 30.0):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.load(resp)


def _levels(entries) -> list[tuple[float, int]]:
    out: list[tuple[float, int]] = []
    for entry in entries or []:
        try:
            out.append((float(entry["pricePerUnit"]), int(entry["amount"])))
        except (KeyError, TypeError, ValueError):
            continue
    return out


def parse_bazaar_payload(payload: dict) -> dict[str, BazaarProduct]:
    """Parse a Hypixel bazaar API payload into BazaarProduct objects."""
    products: dict[str, BazaarProduct] = {}
    raw_products = payload.get("products", {}) if isinstance(payload, dict) else {}
    for item_id, data in raw_products.items():
        if not isinstance(data, dict):
            continue
        qs = data.get("quick_status", {}) or {}

        offer_book = sorted(_levels(data.get("buy_summary")), key=lambda p: p[0])  # cheapest first
        bid_book = sorted(_levels(data.get("sell_summary")), key=lambda p: -p[0])  # highest first

        # Best offer = insta-buy price. Best bid = insta-sell price.
        insta_buy = offer_book[0][0] if offer_book and offer_book[0][0] > 0 else 0.0
        if insta_buy <= 0:
            insta_buy = float(qs.get("buyPrice", 0) or 0)
        insta_sell = bid_book[0][0] if bid_book and bid_book[0][0] > 0 else 0.0
        if insta_sell <= 0:
            insta_sell = float(qs.get("sellPrice", 0) or 0)

        products[item_id] = BazaarProduct(
            item_id=item_id,
            insta_buy=insta_buy,
            insta_sell=insta_sell,
            offer_volume=int(qs.get("buyVolume", 0) or 0),
            bid_volume=int(qs.get("sellVolume", 0) or 0),
            offer_orders=int(qs.get("buyOrders", 0) or 0),
            bid_orders=int(qs.get("sellOrders", 0) or 0),
            insta_buys_week=float(qs.get("buyMovingWeek", 0) or 0),
            insta_sells_week=float(qs.get("sellMovingWeek", 0) or 0),
            offer_book=offer_book,
            bid_book=bid_book,
        )
    return products


def fetch_bazaar_products(timeout: float = 30.0) -> dict[str, BazaarProduct]:
    payload = _get_json(BAZAAR_URL, timeout=timeout)
    if not payload.get("success", False):
        raise RuntimeError(f"Hypixel bazaar API error: {payload.get('cause', 'unknown')}")
    return parse_bazaar_payload(payload)


def fetch_item_names(timeout: float = 30.0) -> dict[str, str]:
    """Map skyblock item id -> display name (strips formatting codes)."""
    import re

    payload = _get_json(ITEMS_URL, timeout=timeout)
    names: dict[str, str] = {}
    for item in payload.get("items", []) or []:
        item_id = item.get("id")
        name = item.get("name")
        if item_id and name:
            names[item_id] = re.sub(r"§.", "", str(name)).strip()
    return names
