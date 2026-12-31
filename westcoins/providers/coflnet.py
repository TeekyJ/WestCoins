"""Coflnet volume provider.

Coflnet tracks real bazaar throughput. Their item pages expose, per item:

    Average insta-buys:  27,952 items/week
    Average insta-sells: 22,179 items/week
    Avg Sell Price: ... / Avg Buy Price: ...

We scrape those public pages (the JSON API paths are not stable/public),
cache results on disk for 6 hours, and degrade gracefully to ``None`` on any
failure — callers then fall back to snapshot-based estimates.
"""

from __future__ import annotations

import json
import re
import time
import urllib.request
from pathlib import Path

from ..models import VelocityInfo

ITEM_PAGE = "https://sky.coflnet.com/item/{item_id}"
USER_AGENT = "WestCoins/0.1 (skyblock bazaar scanner)"
CACHE_TTL_SECONDS = 6 * 3600

_RE_INSTA_BUYS = re.compile(r"Average insta-buys:\s*([\d,]+)\s*items/week")
_RE_INSTA_SELLS = re.compile(r"Average insta-sells:\s*([\d,]+)\s*items/week")
_RE_AVG_SELL = re.compile(r"Avg Sell Price:\s*([\d,]+(?:\.\d+)?)")
_RE_AVG_BUY = re.compile(r"Avg Buy Price:\s*([\d,]+(?:\.\d+)?)")
_RE_SALES_DAY = re.compile(r"About ([\d,]+) sell on the Auction House each day")
_RE_TAG = re.compile(r"<[^>]+>")


def _strip_tags(html: str) -> str:
    text = _RE_TAG.sub(" ", html)
    return re.sub(r"\s+", " ", text)


def _parse_num(s: str) -> float | None:
    try:
        return float(s.replace(",", ""))
    except ValueError:
        return None


def parse_item_page_text(text: str) -> dict:
    """Extract stats from a tag-stripped Coflnet item page."""

    def grab(pattern):
        m = pattern.search(text)
        return _parse_num(m.group(1)) if m else None

    return {
        "weekly_insta_buys": grab(_RE_INSTA_BUYS),
        "weekly_insta_sells": grab(_RE_INSTA_SELLS),
        "avg_sell_price": grab(_RE_AVG_SELL),
        "avg_buy_price": grab(_RE_AVG_BUY),
        "ah_sales_per_day": grab(_RE_SALES_DAY),
    }


class CoflnetProvider:
    def __init__(self, cache_dir: Path, use_cache: bool = True, timeout: float = 20.0):
        self.cache_dir = Path(cache_dir)
        self.use_cache = use_cache
        self.timeout = timeout
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def _cache_path(self, item_id: str) -> Path:
        return self.cache_dir / f"coflnet-{item_id}.json"

    def _read_cache(self, item_id: str):
        if not self.use_cache:
            return None
        path = self._cache_path(item_id)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if time.time() - float(data.get("fetched_at", 0)) > CACHE_TTL_SECONDS:
            return None
        return data

    def _write_cache(self, item_id: str, data: dict) -> None:
        try:
            self._cache_path(item_id).write_text(json.dumps(data), encoding="utf-8")
        except OSError:
            pass

    def fetch_item_page_text(self, item_id: str) -> str | None:
        url = ITEM_PAGE.format(item_id=item_id)
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                html = resp.read().decode("utf-8", errors="ignore")
        except Exception:
            return None
        return _strip_tags(html)

    def get_stats(self, item_id: str) -> dict | None:
        """Raw stats dict (weekly volumes, avg prices) or None."""
        cached = self._read_cache(item_id)
        if cached is not None:
            return cached
        text = self.fetch_item_page_text(item_id)
        if text is None:
            return None

        stats = {"fetched_at": time.time(), **parse_item_page_text(text)}
        if stats["weekly_insta_buys"] is None and stats["avg_sell_price"] is None:
            return None  # page didn't carry bazaar data (wrong id / AH-only item)
        self._write_cache(item_id, stats)
        return stats

    def get_velocity(self, item_id: str) -> VelocityInfo:
        stats = self.get_stats(item_id)
        if stats is None or stats.get("weekly_insta_buys") is None:
            return VelocityInfo(per_day=None, source="none")
        return VelocityInfo(
            per_day=stats["weekly_insta_buys"] / 7.0,
            source="coflnet",
            weekly_insta_buys=stats["weekly_insta_buys"],
            weekly_insta_sells=stats.get("weekly_insta_sells"),
        )
