"""WestCoins unit tests (fixture-based, no network).

Run:  python3 -m unittest discover -s tests -v
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from westcoins.models import BazaarProduct, Recipe, VelocityInfo
from westcoins.providers.coflnet import parse_item_page_text
from westcoins.providers.hypixel import parse_bazaar_payload
from westcoins.providers.snapshots import SnapshotStore
from westcoins.recipes import CostEngine, RecipeBook, parse_neu_item
from westcoins.scoring import (
    BAZAAR_TAX_RATE,
    evaluate_all,
    evaluate_product,
    filter_opportunities,
    sort_opportunities,
)


def make_book(recipes):
    """recipes: {item_id: [(ing_id, count), ...]} single-recipe shorthand."""
    book = RecipeBook()
    for item_id, ings in recipes.items():
        book.add_item(
            {
                "internalname": item_id,
                "displayname": item_id.replace("_", " ").title(),
                "recipe": {f"S{i}": f"{ing}:{cnt}" for i, (ing, cnt) in enumerate(ings)},
            },
            item_id,
        )
    return book


def make_product(item_id, insta_buy, insta_sell, sell_volume=1000, sell_book=None, buy_book=None):
    return BazaarProduct(
        item_id=item_id,
        insta_buy=insta_buy,
        insta_sell=insta_sell,
        sell_volume=sell_volume,
        buy_volume=500,
        sell_book=sell_book if sell_book is not None else [(insta_buy, sell_volume)],
        buy_book=buy_book if buy_book is not None else [(insta_sell, 500)],
    )


# ---------------------------------------------------------------------------
# NEU parsing
# ---------------------------------------------------------------------------

class TestNeuParsing(unittest.TestCase):
    def test_real_sample_item(self):
        # Verbatim schema from NEU-REPO items/ENCHANTED_POISONOUS_POTATO.json
        raw = {
            "itemid": "minecraft:poisonous_potato",
            "displayname": "§aEnchanted Poisonous Potato",
            "internalname": "ENCHANTED_POISONOUS_POTATO",
            "recipe": {
                "A1": "", "A2": "POISONOUS_POTATO:32", "A3": "",
                "B1": "POISONOUS_POTATO:32", "B2": "POISONOUS_POTATO:32", "B3": "POISONOUS_POTATO:32",
                "C1": "", "C2": "POISONOUS_POTATO:32", "C3": "",
            },
        }
        item_id, name, recipe = parse_neu_item(raw, "ENCHANTED_POISONOUS_POTATO")
        self.assertEqual(item_id, "ENCHANTED_POISONOUS_POTATO")
        self.assertEqual(name, "Enchanted Poisonous Potato")
        self.assertIsNotNone(recipe)
        self.assertEqual(recipe.ingredients, [("POISONOUS_POTATO", 160)])
        self.assertEqual(recipe.output_count, 1)

    def test_no_recipe(self):
        _id, _name, recipe = parse_neu_item({"internalname": "X", "displayname": "X"}, "X")
        self.assertIsNone(recipe)


# ---------------------------------------------------------------------------
# Cost engine
# ---------------------------------------------------------------------------

class TestCostEngine(unittest.TestCase):
    def test_craft_cheaper_than_buy(self):
        book = make_book({"B": [("A", 2)]})
        engine = CostEngine(book, {"insta": {"A": 100.0, "B": 250.0}})
        self.assertAlmostEqual(engine.unit_cost("B", "insta"), 200.0)
        self.assertAlmostEqual(engine.craft_cost("B", "insta"), 200.0)

    def test_buy_cheaper_than_craft(self):
        book = make_book({"B": [("A", 2)]})
        engine = CostEngine(book, {"insta": {"A": 100.0, "B": 150.0}})
        self.assertAlmostEqual(engine.unit_cost("B", "insta"), 150.0)
        self.assertAlmostEqual(engine.craft_cost("B", "insta"), 200.0)

    def test_cycle_terminates(self):
        book = make_book({"A": [("B", 1)], "B": [("A", 1)]})
        engine = CostEngine(book, {"insta": {"A": 100.0, "B": 120.0}})
        self.assertAlmostEqual(engine.unit_cost("A", "insta"), 100.0)
        # B is cheaper to *craft* from A (100) than to buy (120) — cycle-safe.
        self.assertAlmostEqual(engine.unit_cost("B", "insta"), 100.0)

    def test_unpriced_ingredient_is_inf(self):
        book = make_book({"D": [("ZZZ_MISSING", 1)]})
        engine = CostEngine(book, {"insta": {"D": 50.0}})
        self.assertEqual(engine.craft_cost("D", "insta"), float("inf"))

    def test_multi_output_divides(self):
        book = RecipeBook()
        book.recipes["C"] = [Recipe("C", 4, [("A", 4)])]
        engine = CostEngine(book, {"insta": {"A": 100.0}})
        self.assertAlmostEqual(engine.craft_cost("C", "insta"), 100.0)

    def test_patient_mode_cheaper(self):
        book = make_book({"B": [("A", 2)]})
        engine = CostEngine(book, {"insta": {"A": 100.0}, "patient": {"A": 60.0}})
        self.assertAlmostEqual(engine.craft_cost("B", "patient"), 120.0)
        self.assertLess(
            engine.craft_cost("B", "patient"), engine.craft_cost("B", "insta")
        )

    def test_nested_chain(self):
        # ENCH from 160 RAW; RAW itself craftable from 16 STICK at 1 each.
        book = make_book({"ENCH": [("RAW", 160)], "RAW": [("STICK", 16)]})
        engine = CostEngine(
            book, {"insta": {"STICK": 2.0, "RAW": 100.0, "ENCH": 99999.0}}
        )
        # RAW craft = 32 (< buy 100) -> ENCH craft = 160*32 = 5120
        self.assertAlmostEqual(engine.craft_cost("ENCH", "insta"), 5120.0)


# ---------------------------------------------------------------------------
# Hypixel payload parsing
# ---------------------------------------------------------------------------

class TestBazaarParsing(unittest.TestCase):
    def test_quick_status_wins_over_stale_summary_dust(self):
        payload = {
            "success": True,
            "products": {
                "X": {
                    "product_id": "X",
                    "quick_status": {
                        "sellPrice": 600000.2, "buyPrice": 1047295.05,
                        "sellVolume": 308, "buyVolume": 167,
                        "sellOrders": 7, "buyOrders": 144,
                        "sellMovingWeek": 26, "buyMovingWeek": 30,
                    },
                    # summary contains stale dust levels that must NOT win
                    "sell_summary": [
                        {"pricePerUnit": 600000.2, "amount": 32, "orders": 1},
                        {"pricePerUnit": 57862.0, "amount": 1, "orders": 1},
                        {"pricePerUnit": 0.1, "amount": 256, "orders": 1},
                    ],
                    "buy_summary": [
                        {"pricePerUnit": 1369108.1, "amount": 2, "orders": 1},
                        {"pricePerUnit": 1047295.05, "amount": 1, "orders": 1},
                    ],
                }
            },
        }
        products = parse_bazaar_payload(payload)
        p = products["X"]
        self.assertEqual(p.insta_buy, 600000.2)     # quick_status.sellPrice
        self.assertEqual(p.insta_sell, 1047295.05)  # quick_status.buyPrice
        self.assertEqual(p.depth_at_or_below_best(), 308)  # official sell depth
        self.assertEqual(p.sell_moving_week, 26.0)
        self.assertEqual(p.buy_moving_week, 30.0)

    def test_falls_back_to_summaries_without_quick_status(self):
        payload = {
            "success": True,
            "products": {
                "X": {
                    "product_id": "X",
                    "sell_summary": [
                        {"pricePerUnit": 500.0, "amount": 10, "orders": 1},
                        {"pricePerUnit": 450.0, "amount": 30, "orders": 2},
                    ],
                    "buy_summary": [
                        {"pricePerUnit": 100.0, "amount": 7, "orders": 1},
                        {"pricePerUnit": 300.0, "amount": 3, "orders": 1},
                    ],
                }
            },
        }
        products = parse_bazaar_payload(payload)
        p = products["X"]
        self.assertEqual(p.insta_buy, 450.0)   # cheapest sell offer
        self.assertEqual(p.insta_sell, 300.0)  # highest buy order
        self.assertEqual(p.sell_volume, 0)
        self.assertEqual(p.depth_at_or_below_best(), 0)


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------

class TestScoring(unittest.TestCase):
    def setUp(self):
        # ENCH_X: craft 160 x RAW_X @10 = 1600; sell offer 2000, buy order 1700
        self.book = make_book({"ENCH_X": [("RAW_X", 160)]})
        self.products = {
            "RAW_X": make_product("RAW_X", 10, 8),
            "ENCH_X": make_product("ENCH_X", 2000, 1700),
        }
        self.engine = CostEngine(
            self.book,
            {"insta": {"RAW_X": 10.0, "ENCH_X": 2000.0},
             "patient": {"RAW_X": 8.0, "ENCH_X": 1700.0}},
        )

    def test_margin_after_tax(self):
        opp = evaluate_product(
            self.products["ENCH_X"], self.engine, self.book,
            VelocityInfo(per_day=1000, source="coflnet"), None,
        )
        self.assertIsNotNone(opp)
        self.assertAlmostEqual(opp.craft_cost, 1600.0)
        self.assertAlmostEqual(opp.margin_unit, 2000 * (1 - BAZAAR_TAX_RATE) - 1600)
        self.assertAlmostEqual(opp.insta_margin_unit, 1700 * (1 - BAZAAR_TAX_RATE) - 1600)
        # sell-order route beats insta route by ~296 here
        self.assertGreater(opp.margin_unit, opp.insta_margin_unit)

    def test_inflation_dampens_expected_sales(self):
        base = evaluate_product(
            self.products["ENCH_X"], self.engine, self.book,
            VelocityInfo(per_day=1000, source="coflnet"), 2000.0,  # inflation 1.0
        )
        spiked = evaluate_product(
            self.products["ENCH_X"], self.engine, self.book,
            VelocityInfo(per_day=1000, source="coflnet"), 1000.0,  # inflation 2.0
        )
        self.assertLess(spiked.expected_units_day, base.expected_units_day)
        self.assertLess(spiked.safety, base.safety)
        self.assertLess(spiked.score, base.score)

    def test_unknown_velocity_zero_expected_profit(self):
        opp = evaluate_product(
            self.products["ENCH_X"], self.engine, self.book,
            VelocityInfo(per_day=None, source="none"), None,
        )
        self.assertEqual(opp.expected_profit_day, 0.0)
        self.assertEqual(opp.score, 0.0)
        self.assertLess(opp.confidence, 0.5)

    def test_best_match_prefers_volume_over_raw_margin(self):
        # Y: huge margin, no velocity. X: known velocity.
        book = make_book({"ENCH_X": [("RAW_X", 160)], "WHALE_X": [("RAW_X", 160)]})
        products = dict(self.products)
        products["WHALE_X"] = make_product("WHALE_X", 100000, 90000)
        engine = CostEngine(book, {"insta": {"RAW_X": 10.0, "ENCH_X": 2000.0, "WHALE_X": 100000.0}})
        opps = evaluate_all(
            products, engine, book,
            {"ENCH_X": VelocityInfo(per_day=5000, source="coflnet")}, {},
        )
        ranked = sort_opportunities(opps, "best")
        self.assertEqual(ranked[0].item_id, "ENCH_X")
        by_profit = sort_opportunities(opps, "profit")
        self.assertEqual(by_profit[0].item_id, "WHALE_X")

    def test_filters(self):
        opp = evaluate_product(
            self.products["ENCH_X"], self.engine, self.book,
            VelocityInfo(per_day=100, source="coflnet"), None,
        )
        self.assertEqual(filter_opportunities([opp], min_margin_unit=10_000), [])
        self.assertEqual(len(filter_opportunities([opp], min_margin_unit=100)), 1)
        self.assertEqual(filter_opportunities([opp], min_velocity_per_day=101), [])
        self.assertEqual(filter_opportunities([opp], max_craft_cost=1000), [])

    def test_negative_margin_still_evaluated_but_filterable(self):
        products = dict(self.products)
        products["ENCH_X"] = make_product("ENCH_X", 1500, 1400)  # below craft+tax
        opp = evaluate_product(
            products["ENCH_X"], self.engine, self.book,
            VelocityInfo(per_day=100, source="coflnet"), None,
        )
        self.assertIsNotNone(opp)
        self.assertLess(opp.margin_unit, 0)
        self.assertEqual(filter_opportunities([opp], min_margin_unit=1), [])
        # regression: default min_margin_unit=0.0 must still exclude negatives
        self.assertEqual(filter_opportunities([opp]), [])


# ---------------------------------------------------------------------------
# Snapshot velocity / baseline
# ---------------------------------------------------------------------------

class TestSnapshots(unittest.TestCase):
    def test_velocity_and_baseline(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            store = SnapshotStore(Path(tmp))
            day = 86400.0
            rows = [
                (0.0, {"X": [100.0, 90.0, 1000, 500], "Y": [5.0, 4.0, 10, 10]}),
                (day, {"X": [110.0, 95.0, 600, 500], "Y": [5.0, 4.0, 10, 10]}),
                (2 * day, {"X": [105.0, 92.0, 200, 500], "Y": [5.0, 4.0, 10, 10]}),
            ]
            vel = store.velocity_estimate("X", rows)
            # drops: 400 + 400 = 800 over 2 days -> 400/day lower bound
            self.assertAlmostEqual(vel.per_day, 400.0)
            self.assertEqual(vel.source, "snapshot")
            self.assertAlmostEqual(store.price_baseline("X", rows), 105.0)
            self.assertIsNone(store.velocity_estimate("X", rows[:1]).per_day)


# ---------------------------------------------------------------------------
# Coflnet page parsing
# ---------------------------------------------------------------------------

class TestCoflnetParsing(unittest.TestCase):
    def test_parse_stripped_page_text(self):
        text = (
            "Enchanted Poisonous Potato Bazaar data Avg Sell Price: 1,733 Coins "
            "Avg Buy Price: 1,297 Coins Average insta-buys: 96,696 items/week "
            "Average insta-sells: 12,345 items/week"
        )
        stats = parse_item_page_text(text)
        self.assertEqual(stats["weekly_insta_buys"], 96696.0)
        self.assertEqual(stats["weekly_insta_sells"], 12345.0)
        self.assertEqual(stats["avg_sell_price"], 1733.0)
        self.assertEqual(stats["avg_buy_price"], 1297.0)


if __name__ == "__main__":
    unittest.main()
