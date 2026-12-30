"""Hypixel official API provider (bazaar order books).

Endpoint: https://api.hypixel.net/v2/skyblock/bazaar  (public, no key needed)

quick_status semantics (verified against live payloads):
  sellPrice  = lowest sell offer  -> what you pay to insta-BUY, and the price
               a matching sell order fills at
  buyPrice   = highest buy order   -> what you get insta-SELLING
  sellVolume / buyVolume = total open order quantity (depth, NOT throughput)

We parse the order-book summaries defensively (min sell offer / max buy
order) so a briefly inconsistent quick_status can't poison the numbers.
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


def parse_bazaar_payload(payload: dict) -> dict[str, BazaarProduct]:
    """Parse a Hypixel bazaar API payload into BazaarProduct objects."""
    products: dict[str, BazaarProduct] = {}
    raw_products = payload.get("products", {}) if isinstance(payload, dict) else {}
    for item_id, data in raw_products.items():
        if not isinstance(data, dict):
            continue
        qs = data.get("quick_status", {}) or {}

        sell_book: list[tuple[float, int]] = []
        for entry in data.get("sell_summary", []) or []:
            try:
                sell_book.append((float(entry["pricePerUnit"]), int(entry["amount"])))
            except (KeyError, TypeError, ValueError):
                continue
        buy_book: list[tuple[float, int]] = []
        for entry in data.get("buy_summary", []) or []:
            try:
                buy_book.append((float(entry["pricePerUnit"]), int(entry["amount"])))
            except (KeyError, TypeError, ValueError):
                continue
        sell_book.sort(key=lambda p: p[0])  # cheapest first
        buy_book.sort(key=lambda p: -p[0])  # highest first

        insta_buy = sell_book[0][0] if sell_book else float(qs.get("sellPrice", 0) or 0)
        insta_sell = buy_book[0][0] if buy_book else float(qs.get("buyPrice", 0) or 0)

        products[item_id] = BazaarProduct(
            item_id=item_id,
            insta_buy=insta_buy,
            insta_sell=insta_sell,
            sell_volume=int(qs.get("sellVolume", 0) or 0),
            buy_volume=int(qs.get("buyVolume", 0) or 0),
            sell_orders=int(qs.get("sellOrders", 0) or 0),
            buy_orders=int(qs.get("buyOrders", 0) or 0),
            sell_book=sell_book,
            buy_book=buy_book,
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
