package com.westcoins.recipes;

import com.westcoins.model.OfferBook;
import com.westcoins.model.Recipe;

import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * Recursive cheapest-cost calculator, depth-aware. Costs are for a quantity,
 * not a single unit: a recipe needing 80 of an ingredient walks that
 * ingredient's offer book for 80 units, and each craft's ingredients scale
 * with the number of crafts. Pricing one unit at the top of the book
 * understates bulk costs.
 * Modes: "insta" (buy at offer prices, depth-aware when an offer book exists)
 * and "patient" (unit prices from the price map).
 */
public final class CostEngine {

	private final NeuBook book;
	private final Map<String, Map<String, Double>> priceMaps;
	private final Map<String, OfferBook> offerBooks;
	private final Map<String, Double> memo = new HashMap<>();

	public CostEngine(NeuBook book, Map<String, Map<String, Double>> priceMaps, Map<String, OfferBook> offerBooks) {
		this.book = book;
		this.priceMaps = priceMaps;
		this.offerBooks = offerBooks;
	}

	/** Cheapest per-unit cost to obtain {@code units} of itemId (buy or craft). */
	public double unitCost(String itemId, String mode, long units) {
		return cost(itemId, units, mode, new HashSet<>()) / units;
	}

	/** Per-unit cost to craft {@code units} of itemId (buying the output is excluded). */
	public double craftCost(String itemId, String mode, long units) {
		double best = Double.POSITIVE_INFINITY;
		for (Recipe recipe : book.recipes.getOrDefault(itemId, List.of())) {
			best = Math.min(best, recipeUnitCost(recipe, units, mode));
		}
		return best;
	}

	/** Per-unit cost to craft {@code units} of one recipe's output, ingredients priced for the batch. */
	public double recipeUnitCost(Recipe recipe, long units, String mode) {
		if (recipe.outputCount() <= 0) {
			return Double.POSITIVE_INFINITY;
		}
		long batches = ceilDiv(units, recipe.outputCount());
		Set<String> visiting = new HashSet<>();
		visiting.add(recipe.outputId());
		double total = batchCost(recipe, batches, mode, visiting);
		return Double.isFinite(total) ? total / (batches * recipe.outputCount()) : Double.POSITIVE_INFINITY;
	}

	/**
	 * Per-unit cost to craft {@code units} by buying every ingredient outright,
	 * with no intermediate crafting. This is what a player who insta-buys every
	 * material pays.
	 */
	public double buyOnlyCost(String itemId, String mode, long units) {
		double best = Double.POSITIVE_INFINITY;
		for (Recipe recipe : book.recipes.getOrDefault(itemId, List.of())) {
			if (recipe.outputCount() <= 0) {
				continue;
			}
			long batches = ceilDiv(units, recipe.outputCount());
			double total = 0.0;
			for (Map.Entry<String, Integer> ing : recipe.ingredients().entrySet()) {
				double sub = buyCost(ing.getKey(), batches * ing.getValue(), mode);
				if (!Double.isFinite(sub)) {
					total = Double.POSITIVE_INFINITY;
					break;
				}
				total += sub;
			}
			if (Double.isFinite(total)) {
				best = Math.min(best, total / (batches * recipe.outputCount()));
			}
		}
		return best;
	}

	/** Total coins for {@code batches} crafts of a recipe (ingredients priced recursively). */
	private double batchCost(Recipe recipe, long batches, String mode, Set<String> visiting) {
		double total = 0.0;
		for (Map.Entry<String, Integer> ing : recipe.ingredients().entrySet()) {
			double sub = cost(ing.getKey(), batches * ing.getValue(), mode, visiting);
			if (!Double.isFinite(sub)) {
				return Double.POSITIVE_INFINITY;
			}
			total += sub;
		}
		return total;
	}

	/** Total coins to buy {@code units} of itemId outright in this mode. */
	private double buyCost(String itemId, long units, String mode) {
		if ("insta".equals(mode)) {
			OfferBook offers = offerBooks.get(itemId);
			if (offers != null) {
				return offers.cost(units);
			}
		}
		Double price = priceMaps.getOrDefault(mode, Map.of()).get(itemId);
		return price != null ? price * units : Double.POSITIVE_INFINITY;
	}

	/** Total coins to obtain {@code units} of itemId: buy them, or craft them, whichever is cheaper. */
	private double cost(String itemId, long units, String mode, Set<String> visiting) {
		String key = mode + "|" + itemId + "|" + units;
		Double memoised = memo.get(key);
		if (memoised != null) {
			return memoised;
		}
		double best = buyCost(itemId, units, mode);
		if (!visiting.contains(itemId)) {
			visiting.add(itemId);
			for (Recipe recipe : book.recipes.getOrDefault(itemId, List.of())) {
				if (recipe.outputCount() <= 0) {
					continue;
				}
				long batches = ceilDiv(units, recipe.outputCount());
				best = Math.min(best, batchCost(recipe, batches, mode, visiting));
			}
			visiting.remove(itemId);
		}
		memo.put(key, best);
		return best;
	}

	private static long ceilDiv(long a, long b) {
		return (a + b - 1) / b;
	}
}
