package com.westcoins.model;

import java.util.List;

/**
 * One product from the Hypixel bazaar API order books.
 *
 * Naming follows what a taker does, matching Hypixel's buy_summary /
 * sell_summary and the in-game Bazaar:
 * <ul>
 *   <li>buy_summary  = sell offers (what an instant buy pays, lowest first)</li>
 *   <li>sell_summary = buy orders  (what an instant sell receives, highest first)</li>
 *   <li>quick_status.buy*  describes the offer side (buyPrice, buyVolume, buyMovingWeek...)</li>
 *   <li>quick_status.sell* describes the bid side   (sellPrice, sellVolume, sellMovingWeek...)</li>
 * </ul>
 */
public final class BazaarProduct {

	/** One price level in an order book summary. */
	public record Level(double price, int amount) {
	}

	public final String itemId;
	/** Best sell offer (lowest). What an instant buy costs per unit. */
	public final double instaBuy;
	/** Best buy order (highest). What an instant sell receives per unit. */
	public final double instaSell;
	/** Units in open sell offers (quick_status.buyVolume). Queue ahead of a new listing. */
	public final int offerVolume;
	/** Units in open buy orders (quick_status.sellVolume). */
	public final int bidVolume;
	public final int offerOrders;
	public final int bidOrders;
	/** Units bought instantly over 7 days (quick_status.buyMovingWeek). */
	public final double instaBuysWeek;
	/** Units sold instantly over 7 days (quick_status.sellMovingWeek). */
	public final double instaSellsWeek;
	/** Cheapest first (display and fallback only). */
	public final List<Level> offerBook;
	/** Highest first (display and fallback only). */
	public final List<Level> bidBook;

	public BazaarProduct(String itemId, double instaBuy, double instaSell,
			int offerVolume, int bidVolume, int offerOrders, int bidOrders,
			double instaBuysWeek, double instaSellsWeek,
			List<Level> offerBook, List<Level> bidBook) {
		this.itemId = itemId;
		this.instaBuy = instaBuy;
		this.instaSell = instaSell;
		this.offerVolume = offerVolume;
		this.bidVolume = bidVolume;
		this.offerOrders = offerOrders;
		this.bidOrders = bidOrders;
		this.instaBuysWeek = instaBuysWeek;
		this.instaSellsWeek = instaSellsWeek;
		this.offerBook = offerBook;
		this.bidBook = bidBook;
	}

	/** Offer book used to price bulk insta-buys of this product. */
	public OfferBook costingBook() {
		List<Level> levels;
		if (!offerBook.isEmpty()) {
			levels = offerBook;
		} else if (instaBuy > 0) {
			// Summary missing: price at the best offer, but only up to the known volume.
			levels = List.of(new Level(instaBuy, 0));
		} else {
			levels = List.of();
		}
		return new OfferBook(levels, offerVolume);
	}

	/**
	 * Queue ahead of a new sell offer: units already in open sell offers.
	 * quick_status.buyVolume is the official total for the offer side.
	 */
	public int depthAtOrBelowBest() {
		return offerVolume;
	}
}
