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
 * quick_status: sellPrice = lowest sell offer (insta-buy),
 * buyPrice = highest buy order (insta-sell),
 * sellVolume/buyVolume = open order depth (NOT throughput).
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

			List<BazaarProduct.Level> sellBook = parseBook(data, "sell_summary");
			sellBook.sort(Comparator.comparingDouble(BazaarProduct.Level::price));
			List<BazaarProduct.Level> buyBook = parseBook(data, "buy_summary");
			buyBook.sort((a, b) -> Double.compare(b.price(), a.price()));

			// quick_status.sellPrice / buyPrice are the authoritative insta-buy /
			// insta-sell prices. The order-book summaries also contain stale dust
			// levels (e.g. 256 units at 0.1 coins) that poison naive min/max picks,
			// so only fall back to them when quick_status is missing.
			double instaBuy = optDouble(qs, "sellPrice", 0);
			if (instaBuy <= 0 && !sellBook.isEmpty()) {
				instaBuy = sellBook.get(0).price();
			}
			double instaSell = optDouble(qs, "buyPrice", 0);
			if (instaSell <= 0 && !buyBook.isEmpty()) {
				instaSell = buyBook.get(0).price();
			}

			products.put(itemId, new BazaarProduct(
					itemId, instaBuy, instaSell,
					(int) optDouble(qs, "sellVolume", 0),
					(int) optDouble(qs, "buyVolume", 0),
					(int) optDouble(qs, "sellOrders", 0),
					(int) optDouble(qs, "buyOrders", 0),
					optDouble(qs, "sellMovingWeek", 0),
					optDouble(qs, "buyMovingWeek", 0),
					sellBook, buyBook));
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
