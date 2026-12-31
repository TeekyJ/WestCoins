package com.westcoins.net;

import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import com.westcoins.model.BazaarProduct;

import java.io.IOException;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Hypixel official API (public bazaar endpoint, no key needed).
 *
 * Side semantics (checked against live payloads and against Coflnet's
 * "Buy information" / "Sell information" blocks for the same items):
 * <ul>
 *   <li>buy_summary = sell offers, lowest first. Cheapest = insta-buy price.</li>
 *   <li>sell_summary = buy orders, highest first. Best = insta-sell price.</li>
 *   <li>quick_status.buy* = offer side (buyPrice, buyVolume, buyMovingWeek = insta-buys).</li>
 *   <li>quick_status.sell* = bid side (sellPrice, sellVolume, sellMovingWeek = insta-sells).</li>
 * </ul>
 * quick_status prices are volume-weighted averages over the top of the book,
 * not the best price, so the best level of each summary is used and quick_status
 * is only a fallback when a summary is empty.
 */
public final class HypixelApi {

	public static final String BAZAAR_URL = "https://api.hypixel.net/v2/skyblock/bazaar";

	private HypixelApi() {
	}

	public static Map<String, BazaarProduct> fetchBazaar() throws IOException, InterruptedException {
		String body = Http.getString(BAZAAR_URL);
		JsonObject payload = JsonParser.parseString(body).getAsJsonObject();
		if (!payload.has("success") || !payload.get("success").getAsBoolean()) {
			throw new IOException("Hypixel bazaar API error");
		}
		return parseBazaarPayload(payload);
	}

	public static Map<String, BazaarProduct> parseBazaarPayload(JsonObject payload) {
		Map<String, BazaarProduct> products = new LinkedHashMap<>();
		if (!payload.has("products") || !payload.get("products").isJsonObject()) {
			return products;
		}
		for (Map.Entry<String, JsonElement> entry : payload.getAsJsonObject("products").entrySet()) {
			String itemId = entry.getKey();
			if (!entry.getValue().isJsonObject()) {
				continue;
			}
			JsonObject data = entry.getValue().getAsJsonObject();
			JsonObject qs = data.has("quick_status") && data.get("quick_status").isJsonObject()
					? data.getAsJsonObject("quick_status") : new JsonObject();

			// buy_summary = sell offers (cheapest first); the cheapest is the insta-buy price.
			List<BazaarProduct.Level> offerBook = parseBook(data, "buy_summary");
			offerBook.sort(Comparator.comparingDouble(BazaarProduct.Level::price));
			// sell_summary = buy orders (highest first); the best one is the insta-sell price.
			List<BazaarProduct.Level> bidBook = parseBook(data, "sell_summary");
			bidBook.sort((a, b) -> Double.compare(b.price(), a.price()));

			double instaBuy = !offerBook.isEmpty() && offerBook.get(0).price() > 0
					? offerBook.get(0).price() : optDouble(qs, "buyPrice", 0);
			double instaSell = !bidBook.isEmpty() && bidBook.get(0).price() > 0
					? bidBook.get(0).price() : optDouble(qs, "sellPrice", 0);

			products.put(itemId, new BazaarProduct(
					itemId, instaBuy, instaSell,
					(int) optDouble(qs, "buyVolume", 0),
					(int) optDouble(qs, "sellVolume", 0),
					(int) optDouble(qs, "buyOrders", 0),
					(int) optDouble(qs, "sellOrders", 0),
					optDouble(qs, "buyMovingWeek", 0),
					optDouble(qs, "sellMovingWeek", 0),
					offerBook, bidBook));
		}
		return products;
	}

	private static List<BazaarProduct.Level> parseBook(JsonObject data, String key) {
		List<BazaarProduct.Level> levels = new ArrayList<>();
		if (!data.has(key) || !data.get(key).isJsonArray()) {
			return levels;
		}
		for (JsonElement el : data.getAsJsonArray(key)) {
			if (!el.isJsonObject()) {
				continue;
			}
			JsonObject o = el.getAsJsonObject();
			if (o.has("pricePerUnit") && o.has("amount")) {
				levels.add(new BazaarProduct.Level(o.get("pricePerUnit").getAsDouble(), o.get("amount").getAsInt()));
			}
		}
		return levels;
	}

	private static double optDouble(JsonObject obj, String key, double fallback) {
		if (obj != null && obj.has(key) && obj.get(key).isJsonPrimitive()) {
			try {
				return obj.get(key).getAsDouble();
			} catch (NumberFormatException ignored) {
				return fallback;
			}
		}
		return fallback;
	}
}
