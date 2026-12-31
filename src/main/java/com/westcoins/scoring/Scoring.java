package com.westcoins.scoring;

import com.westcoins.model.BazaarProduct;
import com.westcoins.model.Opportunity;
import com.westcoins.model.VelocityInfo;
import com.westcoins.recipes.CostEngine;
import com.westcoins.recipes.NeuBook;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.Map;

/**
 * Opportunity scoring — direct port of the Python engine.
 * margin = sellOrderPrice * (1 - 1.25% tax) - craftCost, then discounted by
 * velocity, inflation (sell-through cut by 1/inflation), queue depth, and a
 * safety score. Best-match score = expProfitDay * (0.35 + 0.65*safety/100).
 */
public final class Scoring {

	public static final double BAZAAR_TAX_RATE = 0.0125;
	private static final double FRONT_SHARE_WHILE_UNDERCUTTING = 0.35;

	private Scoring() {
	}

	public static int computeSafety(double inflation, double marginPct, Double velocityPerDay,
			int depthAhead, double craftCost, double sellPrice, Double baselinePrice) {
		double safety = 100.0;
		if (inflation > 1.25) {
			safety -= Math.min(40.0, 30.0 * (inflation - 1.25));
		}
		if (velocityPerDay == null) {
			safety -= 15.0;
		} else if (velocityPerDay < 10) {
			safety -= 35.0;
		} else if (velocityPerDay < 50) {
			safety -= 20.0;
		} else if (velocityPerDay < 200) {
			safety -= 8.0;
		}
		if (marginPct > 10) {
			safety -= 25.0;
		} else if (marginPct > 3) {
			safety -= 12.0;
		} else if (marginPct > 1.5) {
			safety -= 5.0;
		}
		if (depthAhead > 50_000) {
			safety -= 15.0;
		} else if (depthAhead > 5_000) {
			safety -= 7.0;
		}
		if (craftCost > 200_000_000) {
			safety -= 18.0;
		} else if (craftCost > 50_000_000) {
			safety -= 10.0;
		} else if (craftCost > 10_000_000) {
			safety -= 4.0;
		}
		if (baselinePrice != null && baselinePrice > 0 && sellPrice < 0.7 * baselinePrice) {
			safety -= 10.0;
		}
		return (int) Math.max(0, Math.min(100, Math.round(safety)));
	}

	public static Opportunity evaluateProduct(BazaarProduct product, CostEngine engine, NeuBook book,
			VelocityInfo velocity, Double baselinePrice, int qty, boolean undercut, boolean computePatient) {
		double sellPrice = product.instaBuy;
		if (sellPrice <= 0) {
			return null;
		}
		double craftCost = engine.craftCost(product.itemId, "insta", qty);
		if (!Double.isFinite(craftCost) || craftCost <= 0) {
			return null;
		}

		Opportunity opp = new Opportunity();
		opp.itemId = product.itemId;
		opp.name = book.displayName(product.itemId);
		opp.craftCost = craftCost;
		if (computePatient) {
			double patient = engine.craftCost(product.itemId, "patient", qty);
			opp.craftCostPatient = Double.isFinite(patient) ? patient : Double.NaN;
		}
		opp.sellPrice = sellPrice;
		opp.instaSellPrice = product.instaSell;
		opp.marginUnit = sellPrice * (1.0 - BAZAAR_TAX_RATE) - craftCost;
		opp.instaMarginUnit = product.instaSell * (1.0 - BAZAAR_TAX_RATE) - craftCost;
		opp.marginPct = craftCost > 0 ? opp.marginUnit / craftCost : 0.0;
		opp.inflation = baselinePrice != null && baselinePrice > 0 ? sellPrice / baselinePrice : 1.0;
		opp.baselinePrice = baselinePrice != null ? baselinePrice : Double.NaN;
		opp.velocityPerDay = velocity != null ? velocity.perDay() : Double.NaN;
		opp.velocitySource = velocity != null ? velocity.source() : "none";
		opp.depthAhead = product.depthAtOrBelowBest();
		opp.qtyAssumed = qty;

		double v = opp.velocityPerDay;
		if (!Double.isNaN(v) && v > 0) {
			double matchingShare = opp.depthAhead > 0 ? (double) qty / (qty + opp.depthAhead) : 1.0;
			double share = undercut ? Math.max(matchingShare, FRONT_SHARE_WHILE_UNDERCUTTING) : matchingShare;
			double inflationFactor = opp.inflation > 1 ? Math.max(0.05, 1.0 / opp.inflation) : 1.0;
			double dailyUnits = Math.min(v, v * share * inflationFactor);
			opp.daysToClear = dailyUnits > 0 ? qty / dailyUnits : Double.NaN;
			opp.expectedUnitsDay = dailyUnits;
		} else {
			opp.expectedUnitsDay = 0.0;
			opp.daysToClear = Double.NaN;
		}
		opp.expectedProfitDay = Math.max(0.0, opp.marginUnit) * opp.expectedUnitsDay;
		opp.expectedProfitHour = opp.expectedProfitDay / 24.0;
		opp.safety = computeSafety(opp.inflation, opp.marginPct,
				Double.isNaN(v) ? null : v, opp.depthAhead, craftCost, sellPrice, baselinePrice);

		double confidence = 0.35;
		if ("coflnet".equals(opp.velocitySource)) {
			confidence = 0.85;
		} else if ("bazaar-moving".equals(opp.velocitySource)) {
			confidence = 0.8;
		} else if ("snapshot".equals(opp.velocitySource)) {
			confidence = 0.6;
		}
		if (baselinePrice != null) {
			confidence = Math.min(1.0, confidence + 0.15);
		}
		opp.confidence = confidence;
		opp.score = opp.expectedProfitDay * (0.35 + 0.65 * opp.safety / 100.0);
		return opp;
	}

	public static List<Opportunity> evaluateAll(Map<String, BazaarProduct> products, CostEngine engine,
			NeuBook book, Map<String, VelocityInfo> velocityMap, Map<String, Double> baselineMap,
			int qty, boolean undercut, boolean computePatient) {
		List<Opportunity> out = new ArrayList<>();
		for (String itemId : book.recipes.keySet()) {
			BazaarProduct product = products.get(itemId);
			if (product == null) {
				continue;
			}
			VelocityInfo velocity = velocityMap.getOrDefault(itemId, VelocityInfo.NONE);
			Opportunity opp = evaluateProduct(product, engine, book, velocity,
					baselineMap.get(itemId), qty, undercut, computePatient);
			if (opp != null) {
				out.add(opp);
			}
		}
		return out;
	}

	public record Filters(double minMarginUnit, double minMarginPct, Double minVelocityPerDay,
			Double maxCraftCost, int minSafety, String text) {
		public static Filters defaults() {
			return new Filters(0.0, 0.0, null, null, 0, null);
		}
	}

	public static List<Opportunity> filter(List<Opportunity> opps, Filters f) {
		List<Opportunity> out = new ArrayList<>();
		for (Opportunity o : opps) {
			if (o.marginUnit < f.minMarginUnit()) continue;
			if (o.marginPct < f.minMarginPct()) continue;
			if (f.minVelocityPerDay() != null && (Double.isNaN(o.velocityPerDay) || o.velocityPerDay < f.minVelocityPerDay())) continue;
			if (f.maxCraftCost() != null && o.craftCost > f.maxCraftCost()) continue;
			if (o.safety < f.minSafety()) continue;
			if (f.text() != null && !f.text().isEmpty()) {
				String needle = f.text().toLowerCase();
				if (!o.itemId.toLowerCase().contains(needle) && !o.name.toLowerCase().contains(needle)) continue;
			}
			out.add(o);
		}
		return out;
	}

	public static final Map<String, Comparator<Opportunity>> SORTS = Map.of(
			"best", Comparator.comparingDouble((Opportunity o) -> -o.score).thenComparingDouble(o -> -o.marginUnit),
			"profit", Comparator.comparingDouble((Opportunity o) -> -o.marginUnit).thenComparingDouble(o -> -o.score),
			"perday", Comparator.comparingDouble((Opportunity o) -> -o.expectedProfitDay).thenComparingDouble(o -> -o.marginUnit),
			"margin", Comparator.comparingDouble((Opportunity o) -> -o.marginPct).thenComparingDouble(o -> -o.marginUnit),
			"safety", Comparator.comparingInt((Opportunity o) -> -o.safety).thenComparingDouble(o -> -o.expectedProfitDay),
			"velocity", Comparator.comparingDouble((Opportunity o) -> -(Double.isNaN(o.velocityPerDay) ? -1 : o.velocityPerDay)).thenComparingDouble(o -> -o.marginUnit)
	);

	public static List<Opportunity> sort(List<Opportunity> opps, String sort) {
		List<Opportunity> out = new ArrayList<>(opps);
		out.sort(SORTS.getOrDefault(sort, SORTS.get("best")));
		return out;
	}
}
