package com.westcoins.model;

import java.util.List;

/**
 * Sell offers for one product, cheapest first, used to price bulk insta-buys.
 * levels = the visible top of the book; totalVolume = full open offer volume,
 * which can include units below the visible levels (Hypixel returns ~30 levels).
 */
public final class OfferBook {

	public final List<BazaarProduct.Level> levels;
	public final long totalVolume;

	public OfferBook(List<BazaarProduct.Level> levels, long totalVolume) {
		this.levels = levels;
		this.totalVolume = totalVolume;
	}

	/**
	 * Coins to insta-buy {@code units}, walking the book from the cheapest offer.
	 * Returns +Infinity if the book cannot supply that many units. Units beyond
	 * the visible levels are priced at the deepest visible level.
	 */
	public double cost(long units) {
		if (units <= 0) {
			return 0.0;
		}
		long visible = 0;
		for (BazaarProduct.Level level : levels) {
			visible += level.amount();
		}
		if (levels.isEmpty() || units > Math.max(totalVolume, visible)) {
			return Double.POSITIVE_INFINITY;
		}
		double remaining = units;
		double total = 0.0;
		for (BazaarProduct.Level level : levels) {
			double take = Math.min(remaining, level.amount());
			total += take * level.price();
			remaining -= take;
			if (remaining <= 0) {
				return total;
			}
		}
		return total + remaining * levels.get(levels.size() - 1).price();
	}
}
