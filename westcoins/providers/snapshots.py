"""Local snapshot store.

Every scan appends one JSON line with the order-book state for all products.
Over time this yields, without any external service:

* velocity estimates — sell-offer volume that *disappears* between snapshots
  is a lower bound on items insta-bought in between (fills), divided by the
  elapsed time;
* price baselines — the median insta-buy price across snapshots, used to
  detect inflated/spiked prices that are unlikely to sell through.

The longer the tool runs (``scan --watch`` polls periodically), the better
these get. Snapshots are small: ~700 products × 4 numbers per line.
"""

from __future__ import annotations

import json
import statistics
import time
from pathlib import Path

from ..models import BazaarProduct, VelocityInfo


class SnapshotStore:
    def __init__(self, cache_dir: Path):
        # v2: columns are [insta_buy, insta_sell, offer_volume, bid_volume].
        # v1 files (snapshots.jsonl) stored the sides swapped, so never mix them.
        self.path = Path(cache_dir) / "snapshots-v2.jsonl"
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def append(self, products: dict[str, BazaarProduct], ts: float | None = None) -> None:
        """Append one snapshot. Only prices + volumes are stored."""
        row = {
            "ts": ts if ts is not None else time.time(),
            "p": {
                item_id: [p.insta_buy, p.insta_sell, p.offer_volume, p.bid_volume]
                for item_id, p in products.items()
            },
        }
        try:
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, separators=(",", ":")) + "\n")
        except OSError:
            pass

    def load(self) -> list[tuple[float, dict[str, list]]]:
        if not self.path.exists():
            return []
        rows: list[tuple[float, dict[str, list]]] = []
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        for line in lines:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
                rows.append((float(row["ts"]), row["p"]))
            except (ValueError, KeyError, TypeError):
                continue
        rows.sort(key=lambda r: r[0])
        return rows

    def velocity_estimate(self, item_id: str, rows: list | None = None) -> VelocityInfo:
        """Lower-bound insta-buys/day from sell-offer volume drops between snapshots."""
        if rows is None:
            rows = self.load()
        if len(rows) < 2:
            return VelocityInfo(per_day=None, source="none")
        filled = 0.0
        prev_vol = None
        first_ts = None
        last_ts = None
        for ts, products in rows:
            entry = products.get(item_id)
            if not entry:
                prev_vol = None
                continue
            vol = float(entry[2])  # offer volume: units taken from sell offers
            if first_ts is None:
                first_ts = ts
            last_ts = ts
            if prev_vol is not None:
                filled += max(0.0, prev_vol - vol)
            prev_vol = vol
        if first_ts is None or last_ts is None or last_ts <= first_ts:
            return VelocityInfo(per_day=None, source="none")
        days = (last_ts - first_ts) / 86400.0
        if days <= 0:
            return VelocityInfo(per_day=None, source="none")
        # Require a minimum observation window so one lucky interval can't
        # produce a wild rate.
        if days < 1.0 / 24.0:
            return VelocityInfo(per_day=None, source="none")
        return VelocityInfo(per_day=filled / days, source="snapshot")

    def price_baseline(self, item_id: str, rows: list | None = None) -> float | None:
        """Median insta-buy price across snapshots (needs >= 3 samples)."""
        if rows is None:
            rows = self.load()
        prices = []
        for _ts, products in rows:
            entry = products.get(item_id)
            if entry and float(entry[0]) > 0:
                prices.append(float(entry[0]))
        if len(prices) < 3:
            return None
        return statistics.median(prices)
