"""Recipe book (NEU repo) + recursive craft-cost engine.

Recipes come from the NotEnoughUpdates-REPO (items/*.json). Each item file
has an ``internalname`` and a ``recipe`` grid: slots A1..C3 whose values look
like ``"POISONOUS_POTATO:32"`` (item id + count per slot) or ``""`` (empty).

Craft cost for an item = cheapest of:
  1. insta-buying it on the bazaar (the relevant price map),
  2. buying it from an NPC (when NPC buy prices are known),
  3. crafting it: sum of ingredient costs / output count,
computed recursively with memoisation and cycle protection.

Two price maps are supported because they answer different questions:
  * ``insta``    — ingredients at insta-buy prices (fast, what a flip bot pays)
  * ``patient``  — ingredients at insta-sell prices (fill buy orders, cheaper
                   but slow); used for a secondary cost column.
"""

from __future__ import annotations

import io
import json
import math
import re
import urllib.request
import zipfile
from pathlib import Path

from .models import OfferBook, Recipe

NEU_ZIP_URL = (
    "https://codeload.github.com/NotEnoughUpdates/NotEnoughUpdates-REPO"
    "/zip/refs/heads/master"
)
_REFORMAT = re.compile(r"§.")


def prettify_name(raw: str | None, fallback: str) -> str:
    if not raw:
        return fallback
    name = _REFORMAT.sub("", raw)
    name = re.sub(r"&[0-9a-fk-or]", "", name)
    return name.strip() or fallback


def _parse_ingredient_token(token: str) -> tuple[str, int] | None:
    """Parse one NEU recipe slot token like 'POISONOUS_POTATO:32'."""
    if not token:
        return None
    token = token.strip()
    if not token:
        return None
    parts = token.split(":")
    count = 1
    if parts and parts[-1].isdigit() and len(parts) >= 2:
        count = int(parts[-1])
        parts = parts[:-1]
    item_id = ":".join(parts)
    # Vanilla references e.g. "minecraft:poisonous_potato" -> "POISONOUS_POTATO"
    if item_id.startswith("minecraft:"):
        item_id = item_id.split(":", 1)[1].upper()
    return item_id, count


def parse_neu_item(raw: dict, fallback_id: str) -> tuple[str, str, Recipe | None]:
    """Return (item_id, display_name, recipe_or_None) for one NEU item dict."""
    item_id = str(raw.get("internalname") or fallback_id)
    name = prettify_name(raw.get("displayname"), item_id)

    recipe_raw = raw.get("recipe")
    if not recipe_raw:
        return item_id, name, None

    counts: dict[str, int] = {}
    if isinstance(recipe_raw, dict):
        tokens = list(recipe_raw.values())
    elif isinstance(recipe_raw, list):
        tokens = [str(t) for t in recipe_raw]
    else:
        return item_id, name, None

    for token in tokens:
        parsed = _parse_ingredient_token(str(token))
        if parsed is None:
            continue
        ing_id, cnt = parsed
        counts[ing_id] = counts.get(ing_id, 0) + cnt

    if not counts:
        return item_id, name, None

    output_count = 1
    for key in ("output_amount", "recipeoutputamount", "amount"):
        val = raw.get(key)
        if isinstance(val, int) and val > 0:
            output_count = val
            break

    return item_id, name, Recipe(
        output_id=item_id,
        output_count=output_count,
        ingredients=sorted(counts.items()),
    )


class RecipeBook:
    def __init__(self):
        self.recipes: dict[str, list[Recipe]] = {}
        self.names: dict[str, str] = {}
        # NPC buy prices are not consistently present in NEU item files;
        # kept as an optional overlay (filled when a data source provides them).
        self.npc_buy: dict[str, float] = {}

    def add_item(self, raw: dict, fallback_id: str) -> None:
        item_id, name, recipe = parse_neu_item(raw, fallback_id)
        if name:
            self.names[item_id] = name
        if recipe is not None:
            self.recipes.setdefault(item_id, []).append(recipe)

    @classmethod
    def from_directory(cls, items_dir: Path) -> "RecipeBook":
        book = cls()
        items_dir = Path(items_dir)
        if items_dir.name != "items" and (items_dir / "items").is_dir():
            items_dir = items_dir / "items"
        for path in sorted(items_dir.glob("*.json")):
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            book.add_item(raw, path.stem)
        return book

    @classmethod
    def from_zip_bytes(cls, data: bytes) -> "RecipeBook":
        book = cls()
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            for info in zf.infolist():
                name = info.filename
                if "/items/" not in name or not name.endswith(".json"):
                    continue
                try:
                    raw = json.loads(zf.read(info.filename).decode("utf-8"))
                except (ValueError, UnicodeDecodeError, KeyError):
                    continue
                stem = Path(name).stem
                book.add_item(raw, stem)
        return book

    @classmethod
    def download(cls, cache_dir: Path, timeout: float = 120.0) -> "RecipeBook":
        """Download the NEU repo zip once and cache the parsed book as JSON."""
        cache_dir = Path(cache_dir)
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache_file = cache_dir / "neu-book.json"
        if cache_file.exists():
            try:
                data = json.loads(cache_file.read_text(encoding="utf-8"))
                return cls._from_cache(data)
            except (OSError, ValueError):
                pass  # fall through and re-download
        req = urllib.request.Request(
            NEU_ZIP_URL, headers={"User-Agent": "WestCoins/0.1 (skyblock bazaar scanner)"}
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            blob = resp.read()
        book = cls.from_zip_bytes(blob)
        try:
            cache_file.write_text(json.dumps(book._to_cache()), encoding="utf-8")
        except (OSError, TypeError, ValueError):
            pass
        return book

    def _to_cache(self) -> dict:
        return {
            "names": self.names,
            "recipes": {
                item_id: [
                    {"output_count": r.output_count, "ingredients": r.ingredients}
                    for r in recipes
                ]
                for item_id, recipes in self.recipes.items()
            },
        }

    @classmethod
    def _from_cache(cls, data: dict) -> "RecipeBook":
        book = cls()
        book.names = dict(data.get("names", {}))
        for item_id, recipe_list in (data.get("recipes", {}) or {}).items():
            parsed = []
            for entry in recipe_list or []:
                try:
                    parsed.append(
                        Recipe(
                            output_id=item_id,
                            output_count=int(entry["output_count"]),
                            ingredients=[(str(i), int(c)) for i, c in entry["ingredients"]],
                        )
                    )
                except (KeyError, TypeError, ValueError):
                    continue
            if parsed:
                book.recipes[item_id] = parsed
        return book

    def display_name(self, item_id: str, fallback_names: dict[str, str] | None = None) -> str:
        if item_id in self.names:
            return self.names[item_id]
        if fallback_names and item_id in fallback_names:
            return fallback_names[item_id]
        return item_id.replace("_", " ").title()


class CostEngine:
    """Recursive cheapest-cost calculator over a RecipeBook + price maps.

    Costs are for a quantity, not a single unit. A recipe that needs 80 of an
    ingredient is priced by walking that ingredient's order book for 80 units
    (``offer_books``), and each craft's ingredients scale with the number of
    crafts. Pricing one unit at the top of the book understates bulk costs.

    Modes: ``insta`` (buy at offer prices, depth-aware when ``offer_books`` is
    given) and ``patient`` (unit prices from ``price_maps``).
    """

    def __init__(
        self,
        book: RecipeBook,
        price_maps: dict[str, dict[str, float]],
        npc_buy: dict[str, float] | None = None,
        offer_books: dict[str, OfferBook] | None = None,
    ):
        self.book = book
        self.price_maps = price_maps  # e.g. {"insta": {...}, "patient": {...}}
        self.npc_buy = npc_buy or {}
        self.offer_books = offer_books or {}
        self._memo: dict[tuple[str, int, str], float] = {}

    def unit_cost(self, item_id: str, mode: str = "insta", units: int = 1) -> float:
        """Cheapest per-unit cost to obtain ``units`` of item_id (buy or craft).

        Returns inf when the item can neither be bought (no price) nor
        crafted from priced ingredients.
        """
        return self._cost(item_id, units, mode, visiting=set()) / units

    def craft_cost(self, item_id: str, mode: str = "insta", units: int = 1) -> float:
        """Per-unit cost to *craft* ``units`` of item_id (buying the output is excluded).

        Ingredients are priced for the full batch, so bulk costs reflect the
        depth of each order book.
        """
        best = float("inf")
        for recipe in self.book.recipes.get(item_id, []):
            best = min(best, self.recipe_cost(recipe, units, mode))
        return best

    def recipe_cost(self, recipe: Recipe, units: int, mode: str = "insta") -> float:
        """Per-unit cost to craft ``units`` of ``recipe``'s output, ingredients priced for the batch."""
        if recipe.output_count <= 0:
            return float("inf")
        batches = _ceil_div(units, recipe.output_count)
        total = self._recipe_cost(recipe, batches, mode, visiting={recipe.output_id})
        return total / (batches * recipe.output_count) if math.isfinite(total) else float("inf")

    def buy_only_cost(self, item_id: str, mode: str = "insta", units: int = 1) -> float:
        """Per-unit cost to craft ``units`` by buying every ingredient outright.

        Ingredients are not crafted, so this is what a player who insta-buys
        every material pays.
        """
        best = float("inf")
        for recipe in self.book.recipes.get(item_id, []):
            if recipe.output_count <= 0:
                continue
            batches = _ceil_div(units, recipe.output_count)
            total = 0.0
            for ing_id, count in recipe.ingredients:
                sub = self._buy_cost(ing_id, batches * count, mode)
                if not math.isfinite(sub):
                    total = float("inf")
                    break
                total += sub
            if math.isfinite(total):
                best = min(best, total / (batches * recipe.output_count))
        return best

    def _buy_cost(self, item_id: str, units: int, mode: str) -> float:
        """Total coins to buy ``units`` of item_id outright in this mode."""
        if mode == "insta" and item_id in self.offer_books:
            best = self.offer_books[item_id].cost(units)
        else:
            price = self.price_maps.get(mode, {}).get(item_id)
            best = price * units if price is not None else float("inf")
        npc_price = self.npc_buy.get(item_id)
        if npc_price is not None:
            best = min(best, npc_price * units)
        return best

    def _recipe_cost(self, recipe: Recipe, batches: int, mode: str, visiting: set[str]) -> float:
        """Total coins for ``batches`` crafts of ``recipe`` (ingredients priced recursively)."""
        total = 0.0
        for ing_id, count in recipe.ingredients:
            sub = self._cost(ing_id, batches * count, mode, visiting)
            if not math.isfinite(sub):
                return float("inf")
            total += sub
        return total

    def _cost(self, item_id: str, units: int, mode: str, visiting: set[str]) -> float:
        """Total coins to obtain ``units`` of item_id: buy them, or craft them, whichever is cheaper."""
        key = (item_id, units, mode)
        if key in self._memo:
            return self._memo[key]
        best = self._buy_cost(item_id, units, mode)

        if item_id not in visiting:
            visiting.add(item_id)
            for recipe in self.book.recipes.get(item_id, []):
                if recipe.output_count <= 0:
                    continue
                batches = _ceil_div(units, recipe.output_count)
                best = min(best, self._recipe_cost(recipe, batches, mode, visiting))
            visiting.discard(item_id)

        self._memo[key] = best
        return best


def _ceil_div(a: int, b: int) -> int:
    return -(-a // b)
