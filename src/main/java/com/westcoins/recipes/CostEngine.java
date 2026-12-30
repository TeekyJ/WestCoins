package com.westcoins.recipes;

import com.westcoins.model.Recipe;

import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * Recursive cheapest-cost calculator. unitCost = min(buy on the price map,
 * craft from ingredients). craftCost = crafting only (what a flip pays).
 * Modes: "insta" (ingredients at insta-buy prices) and "patient"
 * (ingredients at insta-sell / buy-order prices).
 */
public final class CostEngine {

	private final NeuBook book;
	private final Map<String, Map<String, Double>> priceMaps;
	private final Map<String, Double> memo = new HashMap<>();

	public CostEngine(NeuBook book, Map<String, Map<String, Double>> priceMaps) {
		this.book = book;
		this.priceMaps = priceMaps;
	}

	public double unitCost(String itemId, String mode) {
		return cost(itemId, mode, new HashSet<>());
	}

	/** Cost to craft one unit, ignoring just buying the output itself. */
	public double craftCost(String itemId, String mode) {
		double best = Double.POSITIVE_INFINITY;
		Set<String> visiting = new HashSet<>();
		visiting.add(itemId);
		for (Recipe recipe : book.recipes.getOrDefault(itemId, List.of())) {
			double total = 0.0;
			boolean ok = true;
			for (Map.Entry<String, Integer> ing : recipe.ingredients().entrySet()) {
				double sub = cost(ing.getKey(), mode, visiting);
				if (Double.isInfinite(sub)) {
					ok = false;
					break;
				}
				total += sub * ing.getValue();
			}
			if (ok && recipe.outputCount() > 0) {
				best = Math.min(best, total / recipe.outputCount());
			}
		}
		return best;
	}

	private double cost(String itemId, String mode, Set<String> visiting) {
		String key = mode + "|" + itemId;
		Double memoised = memo.get(key);
		if (memoised != null) {
			return memoised;
		}
		Map<String, Double> prices = priceMaps.getOrDefault(mode, Map.of());
		double best = prices.getOrDefault(itemId, Double.POSITIVE_INFINITY);

		if (!visiting.contains(itemId)) {
			visiting.add(itemId);
			for (Recipe recipe : book.recipes.getOrDefault(itemId, List.of())) {
				double total = 0.0;
				boolean ok = true;
				for (Map.Entry<String, Integer> ing : recipe.ingredients().entrySet()) {
					double sub = cost(ing.getKey(), mode, visiting);
					if (Double.isInfinite(sub)) {
						ok = false;
						break;
					}
					total += sub * ing.getValue();
				}
				if (ok && recipe.outputCount() > 0) {
					best = Math.min(best, total / recipe.outputCount());
				}
			}
			visiting.remove(itemId);
		}

		memo.put(key, best);
		return best;
	}
}
