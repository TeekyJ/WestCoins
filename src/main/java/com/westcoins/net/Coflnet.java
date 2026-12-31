package com.westcoins.net;

import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import com.westcoins.model.VelocityInfo;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Coflnet volume provider. Their JSON API paths are not stable/public, so we
 * scrape the public item pages (which expose "Average insta-buys: X/week")
 * and cache results on disk for 6 hours. Any failure degrades to null and
 * callers fall back to snapshot-based estimates.
 */
public final class Coflnet {

	public static final class Stats {
		public Double weeklyInstaBuys;
		public Double weeklyInstaSells;
		public Double avgSellPrice;
		public Double avgBuyPrice;
	}

	private static final long CACHE_TTL_MS = 6L * 3600 * 1000;
	private static final Pattern RE_INSTA_BUYS = Pattern.compile("Average insta-buys:\\s*([\\d,]+)\\s*items/week");
	private static final Pattern RE_INSTA_SELLS = Pattern.compile("Average insta-sells:\\s*([\\d,]+)\\s*items/week");
	private static final Pattern RE_AVG_SELL = Pattern.compile("Avg Sell Price:\\s*([\\d,]+(?:\\.\\d+)?)");
	private static final Pattern RE_AVG_BUY = Pattern.compile("Avg Buy Price:\\s*([\\d,]+(?:\\.\\d+)?)");
	private static final Pattern RE_TAG = Pattern.compile("<[^>]+>");

	private final Path cacheDir;

	public Coflnet(Path cacheDir) {
		this.cacheDir = cacheDir;
	}

	public static String stripTags(String html) {
		return RE_TAG.matcher(html).replaceAll(" ").replaceAll("\\s+", " ");
	}

	static Stats parsePageText(String text) {
		Stats stats = new Stats();
		stats.weeklyInstaBuys = grab(RE_INSTA_BUYS, text);
		stats.weeklyInstaSells = grab(RE_INSTA_SELLS, text);
		stats.avgSellPrice = grab(RE_AVG_SELL, text);
		stats.avgBuyPrice = grab(RE_AVG_BUY, text);
		return stats;
	}

	private static Double grab(Pattern pattern, String text) {
		Matcher m = pattern.matcher(text);
		if (!m.find()) {
			return null;
		}
		try {
			return Double.parseDouble(m.group(1).replace(",", ""));
		} catch (NumberFormatException e) {
			return null;
		}
	}

	private Path cacheFile(String itemId) {
		return cacheDir.resolve("coflnet-" + itemId + ".json");
	}

	public Stats getStats(String itemId) {
		Stats cached = readCache(itemId);
		if (cached != null) {
			return cached;
		}
		String html;
		try {
			html = Http.getString("https://sky.coflnet.com/item/" + itemId);
		} catch (IOException | InterruptedException e) {
			if (e instanceof InterruptedException) {
				Thread.currentThread().interrupt();
			}
			return null;
		}
		Stats stats = parsePageText(stripTags(html));
		if (stats.weeklyInstaBuys == null && stats.avgSellPrice == null) {
			return null;
		}
		writeCache(itemId, stats);
		return stats;
	}

	public VelocityInfo getVelocity(String itemId) {
		Stats stats = getStats(itemId);
		if (stats == null || stats.weeklyInstaBuys == null) {
			return VelocityInfo.NONE;
		}
		return VelocityInfo.of(stats.weeklyInstaBuys / 7.0, "coflnet");
	}

	private Stats readCache(String itemId) {
		try {
			Path path = cacheFile(itemId);
			if (!Files.exists(path)) {
				return null;
			}
			JsonObject obj = JsonParser.parseString(Files.readString(path, StandardCharsets.UTF_8)).getAsJsonObject();
			long fetchedAt = obj.has("fetchedAt") ? obj.get("fetchedAt").getAsLong() : 0L;
			if (System.currentTimeMillis() - fetchedAt > CACHE_TTL_MS) {
				return null;
			}
			Stats stats = new Stats();
			stats.weeklyInstaBuys = opt(obj, "weeklyInstaBuys");
			stats.weeklyInstaSells = opt(obj, "weeklyInstaSells");
			stats.avgSellPrice = opt(obj, "avgSellPrice");
			stats.avgBuyPrice = opt(obj, "avgBuyPrice");
			return stats;
		} catch (Exception e) {
			return null;
		}
	}

	private void writeCache(String itemId, Stats stats) {
		try {
			Files.createDirectories(cacheDir);
			JsonObject obj = new JsonObject();
			obj.addProperty("fetchedAt", System.currentTimeMillis());
			put(obj, "weeklyInstaBuys", stats.weeklyInstaBuys);
			put(obj, "weeklyInstaSells", stats.weeklyInstaSells);
			put(obj, "avgSellPrice", stats.avgSellPrice);
			put(obj, "avgBuyPrice", stats.avgBuyPrice);
			Files.writeString(cacheFile(itemId), obj.toString(), StandardCharsets.UTF_8);
		} catch (IOException ignored) {
			// cache is best-effort
		}
	}

	private static void put(JsonObject obj, String key, Double value) {
		if (value != null) {
			obj.addProperty(key, value);
		}
	}

	private static Double opt(JsonObject obj, String key) {
		return obj.has(key) && obj.get(key).isJsonPrimitive() ? obj.get(key).getAsDouble() : null;
	}
}
