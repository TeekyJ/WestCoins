package com.westcoins.model;

import java.util.List;

/** One product from the Hypixel bazaar API order books. */
public final class BazaarProduct {

	/** One price level in an order book summary. */
	public record Level(double price, int amount) {
	}

	public final String itemId;
	/** Lowest sell offer — what you pay to insta-buy; a matching sell order fills here. */
	public final double instaBuy;
	/** Highest buy order — what you get insta-selling. */
	public final double instaSell;
	public final int sellVolume;
	public final int buyVolume;
	public final int sellOrders;
	public final int buyOrders;
	/** Ascending by price. */
	public final List<Level> sellBook;
	/** Descending by price. */
	public final List<Level> buyBook;

	public BazaarProduct(String itemId, double instaBuy, double instaSell,
			int sellVolume, int buyVolume, int sellOrders, int buyOrders,
			List<Level> sellBook, List<Level> buyBook) {
		this.itemId = itemId;
		this.instaBuy = instaBuy;
		this.instaSell = instaSell;
		this.sellVolume = sellVolume;
		this.buyVolume = buyVolume;
		this.sellOrders = sellOrders;
		this.buyOrders = buyOrders;
		this.sellBook = sellBook;
		this.buyBook = buyBook;
	}

	/** Quantity sitting in sell offers at or below the insta-buy price (your queue). */
	public int depthAtOrBelowBest() {
		if (sellBook == null || sellBook.isEmpty() || instaBuy <= 0) {
			return sellVolume;
		}
		int depth = 0;
		for (Level level : sellBook) {
			if (level.price() <= instaBuy) {
				depth += level.amount();
			}
		}
		return depth;
	}
}
