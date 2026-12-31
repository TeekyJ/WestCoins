package com.westcoins.model;

import java.util.List;

/** One product from the Hypixel bazaar API order books. */
public final class BazaarProduct {

	/** One price level in an order book summary. */
	public record Level(double price, int amount) {
	}

	public final String itemId;
	/** quick_status.sellPrice — authoritative insta-buy price (lowest real sell offer). */
	public final double instaBuy;
	/** quick_status.buyPrice — authoritative insta-sell price (highest real buy order). */
	public final double instaSell;
	public final int sellVolume;
	public final int buyVolume;
	public final int sellOrders;
	public final int buyOrders;
	/** Real 7-day throughput from quick_status (items moved), used for velocity. */
	public final double sellMovingWeek;
	public final double buyMovingWeek;
	/** Ascending by price (display only; contains stale dust levels). */
	public final List<Level> sellBook;
	/** Descending by price (display only; contains stale dust levels). */
	public final List<Level> buyBook;

	public BazaarProduct(String itemId, double instaBuy, double instaSell,
			int sellVolume, int buyVolume, int sellOrders, int buyOrders,
			double sellMovingWeek, double buyMovingWeek,
			List<Level> sellBook, List<Level> buyBook) {
		this.itemId = itemId;
		this.instaBuy = instaBuy;
		this.instaSell = instaSell;
		this.sellVolume = sellVolume;
		this.buyVolume = buyVolume;
		this.sellOrders = sellOrders;
		this.buyOrders = buyOrders;
		this.sellMovingWeek = sellMovingWeek;
		this.buyMovingWeek = buyMovingWeek;
		this.sellBook = sellBook;
		this.buyBook = buyBook;
	}

	/**
	 * Queue depth: quick_status.sellVolume is the official open sell depth.
	 * The sell_summary book also contains stale dust orders (e.g. 256 units at
	 * 0.1 coins) that would poison a naive sum, so prefer the official number.
	 */
	public int depthAtOrBelowBest() {
		return sellVolume;
	}
}
