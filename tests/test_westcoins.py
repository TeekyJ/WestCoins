"""WestCoins unit tests (fixture-based, no network).

Run:  python3 -m unittest discover -s tests -v
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from westcoins.models import BazaarProduct, OfferBook, Recipe, VelocityInfo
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


def make_product(item_id, insta_buy, insta_sell, offer_volume=1000, offer_book=None, bid_book=None):
    return BazaarProduct(
        item_id=item_id,
        insta_buy=insta_buy,
        insta_sell=insta_sell,
        offer_volume=offer_volume,
        bid_volume=500,
        offer_book=offer_book if offer_book is not None else [(insta_buy, offer_volume)],
        bid_book=bid_book if bid_book is not None else [(insta_sell, 500)],
    )


# ---------------------------------------------------------------------------
# Depth-aware (bulk) costing
# ---------------------------------------------------------------------------

class TestDepthAwareCosting(unittest.TestCase):
    def test_offer_book_walks_levels(self):
        ob = OfferBook(levels=[(10.0, 5), (12.0, 10)], total_volume=15)
        self.assertEqual(ob.cost(0), 0.0)
        self.assertAlmostEqual(ob.cost(1), 10.0)
        self.assertAlmostEqual(ob.cost(5), 50.0)
        self.assertAlmostEqual(ob.cost(8), 50.0 + 3 * 12.0)
        self.assertAlmostEqual(ob.cost(15), 50.0 + 10 * 12.0)
        # more than the open volume cannot be bought instantly
        self.assertEqual(ob.cost(16), float("inf"))

    def test_offer_book_extrapolates_past_visible_levels(self):
        # total volume is larger than the visible top levels
        ob = OfferBook(levels=[(10.0, 5)], total_volume=100)
        self.assertAlmostEqual(ob.cost(10), 50.0 + 5 * 10.0)

    def test_bulk_ingredient_is_priced_by_depth_not_top_of_book(self):
        # Like Fine Sapphire needing 80 Flawed: the best offer alone is not enough.
        book = make_book({"FINE": [("FLAWED", 80)]})
        offers = {"FLAWED": OfferBook(levels=[(10.0, 23), (11.0, 57)], total_volume=80)}
        engine = CostEngine(book, {"insta": {"FLAWED": 10.0}}, offer_books=offers)
        # 23 @ 10 + 57 @ 11 = 857, not 80 @ 10 = 800
        self.assertAlmostEqual(engine.craft_cost("FINE", "insta", 1), 857.0)
        self.assertAlmostEqual(engine.buy_only_cost("FINE", "insta", 1), 857.0)

    def test_nested_craft_scales_ingredients_through_the_chain(self):
        # FINE needs 80 FLAWED, each FLAWED needs 80 ROUGH. Crafting FLAWED is
        # 6400 ROUGH, far more than the top of the ROUGH book.
        book = make_book({"FINE": [("FLAWED", 80)], "FLAWED": [("ROUGH", 80)]})
        offers = {
            "ROUGH": OfferBook(levels=[(3.0, 10), (4.0, 100)], total_volume=10_000),
            "FLAWED": OfferBook(levels=[(500.0, 80)], total_volume=80),
        }
        engine = CostEngine(book, {"insta": {}}, offer_books=offers)
        # 80 FLAWED: buying costs 80 * 500 = 40000; crafting walks 6400 ROUGH
        # = 10 * 3 + 6390 * 4 = 25590 (about 320 each), so crafting wins.
        flawed_80 = engine.unit_cost("FLAWED", "insta", 80)
        self.assertAlmostEqual(flawed_80, (10 * 3 + 6390 * 4) / 80)
        # FINE for one unit: 80 FLAWED at the crafted cost
        self.assertAlmostEqual(engine.craft_cost("FINE", "insta", 1), 80 * flawed_80)
        # buying every ingredient outright is 80 FLAWED at 500 each
        self.assertAlmostEqual(engine.buy_only_cost("FINE", "insta", 1), 80 * 500.0)

    def test_batch_quantity_changes_craft_cost(self):
        # A batch of 16 walks deeper than a single unit does.
        book = make_book({"B": [("A", 4)]})
        offers = {"A": OfferBook(levels=[(10.0, 4), (20.0, 100)], total_volume=104)}
        engine = CostEngine(book, {"insta": {}}, offer_books=offers)
        single = engine.craft_cost("B", "insta", 1)  # 4 A: 4 * 10 = 40
        batch = engine.craft_cost("B", "insta", 16)  # 64 A: 4*10 + 60*20 = 1240, /16
        self.assertAlmostEqual(single, 40.0)
        self.assertAlmostEqual(batch, (4 * 10 + 60 * 20) / 16)
        self.assertGreater(batch, single)

    def test_buy_only_ignores_intermediate_crafting(self):
        book = make_book({"F": [("M", 2)], "M": [("R", 2)]})
        offers = {
            "M": OfferBook(levels=[(1000.0, 10)], total_volume=10),
            "R": OfferBook(levels=[(1.0, 10)], total_volume=10),
        }
        engine = CostEngine(book, {"insta": {}}, offer_books=offers)
        # crafting M from R costs 2, far below buying it at 1000
        self.assertAlmostEqual(engine.craft_cost("F", "insta", 1), 4.0)
        # buying every ingredient outright uses the M book price
        self.assertAlmostEqual(engine.buy_only_cost("F", "insta", 1), 2000.0)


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

# Live Hypixel payload, trimmed: CORRUPTED_BAIT on 2026-12-31. Coflnet's item
# page for the same snapshot shows Buy price 199.9 / Buy volume 1,497,678 /
# 698,368 insta-buys per week, and Sell price 1.9 / Sell volume 491,763 /
# 1,083,630 insta-sells per week. Those match buy_summary, buy*, and sell*.
BAIT_PAYLOAD = {
    "success": True,
    "products": {
        "CORRUPTED_BAIT": {
            "product_id": "CORRUPTED_BAIT",
            "sell_summary": [  # buy orders, highest first
                {"amount": 62382, "pricePerUnit": 1.9, "orders": 1},
                {"amount": 808, "pricePerUnit": 1.8, "orders": 1},
                {"amount": 67929, "pricePerUnit": 0.5, "orders": 1},
            ],
            "buy_summary": [  # sell offers, cheapest first
                {"amount": 10888, "pricePerUnit": 199.9, "orders": 5},
                {"amount": 50138, "pricePerUnit": 245.8, "orders": 1},
                {"amount": 512, "pricePerUnit": 246.0, "orders": 1},
            ],
            "quick_status": {
                "productId": "CORRUPTED_BAIT",
                "sellPrice": 1.9, "sellVolume": 491763, "sellMovingWeek": 1083630, "sellOrders": 11,
                "buyPrice": 237.610716743683, "buyVolume": 1497678, "buyMovingWeek": 698368, "buyOrders": 439,
            },
        }
    },
}

# Live Hypixel payload, trimmed: FACTION_RABBIT_WALKER. Its bid book has a
# 256-unit order at 0.1 coins. A max() over bids must ignore it.
RABBIT_PAYLOAD = {
    "success": True,
    "products": {
        "FACTION_RABBIT_WALKER": {
            "product_id": "FACTION_RABBIT_WALKER",
            "sell_summary": [
                {"amount": 32, "pricePerUnit": 600000.2, "orders": 1},
                {"amount": 4, "pricePerUnit": 57861.9, "orders": 1},
                {"amount": 256, "pricePerUnit": 0.1, "orders": 1},
            ],
            "buy_summary": [
                {"amount": 1, "pricePerUnit": 1047294.9, "orders": 1},
                {"amount": 1, "pricePerUnit": 1047295.0, "orders": 1},
                {"amount": 2, "pricePerUnit": 1369108.0, "orders": 1},
            ],
            "quick_status": {
                "productId": "FACTION_RABBIT_WALKER",
                "sellPrice": 600000.2, "sellVolume": 308, "sellMovingWeek": 26, "sellOrders": 7,
                "buyPrice": 1047295.05, "buyVolume": 167, "buyMovingWeek": 31, "buyOrders": 144,
            },
        }
    },
}


class TestBazaarParsing(unittest.TestCase):
    def test_bait_best_levels_match_coflnet_buy_and_sell_prices(self):
        p = parse_bazaar_payload(BAIT_PAYLOAD)["CORRUPTED_BAIT"]
        self.assertEqual(p.insta_buy, 199.9)   # lowest sell offer (Coflnet "Buy price")
        self.assertEqual(p.insta_sell, 1.9)    # highest buy order (Coflnet "Sell price")
        self.assertEqual(p.offer_volume, 1497678)  # quick_status.buyVolume
        self.assertEqual(p.bid_volume, 491763)     # quick_status.sellVolume
        self.assertEqual(p.insta_buys_week, 698368.0)   # buyMovingWeek = insta-buys
        self.assertEqual(p.insta_sells_week, 1083630.0)  # sellMovingWeek = insta-sells
        self.assertEqual(p.depth_at_or_below_best(), 1497678)
        self.assertEqual(p.offer_orders, 439)
        self.assertEqual(p.bid_orders, 11)

    def test_insta_sell_ignores_dust_bid_and_insta_buy_is_lowest_offer(self):
        p = parse_bazaar_payload(RABBIT_PAYLOAD)["FACTION_RABBIT_WALKER"]
        self.assertEqual(p.insta_buy, 1047294.9)  # not the 1,369,108 top offer
        self.assertEqual(p.insta_sell, 600000.2)  # not the 0.1 dust bid
        self.assertLess(p.insta_sell, p.insta_buy)  # a live book never crosses

    def test_best_offer_is_used_not_the_volume_weighted_average(self):
        # quick_status buyPrice (weighted average) is above the best offer, so
        # the best offer must be used, not the averaged price.
        p = parse_bazaar_payload(BAIT_PAYLOAD)["CORRUPTED_BAIT"]
        self.assertLess(p.insta_buy, 237.61)

    def test_falls_back_to_quick_status_with_correct_sides(self):
        payload = {
            "success": True,
            "products": {
                "X": {
                    "product_id": "X",
                    "quick_status": {
                        "buyPrice": 3000000.0,  # offer side -> insta-buy
                        "sellPrice": 2500000.0,  # bid side -> insta-sell
                        "buyVolume": 40, "sellVolume": 10,
                    },
                }
            },
        }
        p = parse_bazaar_payload(payload)["X"]
        self.assertEqual(p.insta_buy, 3000000.0)
        self.assertEqual(p.insta_sell, 2500000.0)
        self.assertEqual(p.offer_volume, 40)
        self.assertEqual(p.bid_volume, 10)

    def test_summary_fallback_when_quick_status_missing(self):
        payload = {
            "success": True,
            "products": {
                "X": {
                    "product_id": "X",
                    "sell_summary": [  # buy orders, unsorted on purpose
                        {"pricePerUnit": 100.0, "amount": 7},
                        {"pricePerUnit": 300.0, "amount": 3},
                    ],
                    "buy_summary": [  # sell offers, unsorted on purpose
                        {"pricePerUnit": 500.0, "amount": 10},
                        {"pricePerUnit": 450.0, "amount": 30},
                    ],
                }
            },
        }
        p = parse_bazaar_payload(payload)["X"]
        self.assertEqual(p.insta_buy, 450.0)   # cheapest sell offer
        self.assertEqual(p.insta_sell, 300.0)  # highest buy order
        self.assertEqual(p.offer_volume, 0)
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
