package com.westcoins.store;

import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import com.westcoins.model.BazaarProduct;
import com.westcoins.model.VelocityInfo;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Local snapshot store (<cacheDir>/snapshots-v2.jsonl). Every scan appends one
 * line with order-book state. Diffs between snapshots give a lower-bound
 * velocity estimate (sell-offer volume that disappeared = filled insta-buys) and
 * median price baselines for inflation detection.
 *
 * v2 columns: [insta_buy, insta_sell, offer_volume, bid_volume]. The v1 file
 * (snapshots.jsonl) had the sides swapped, so it is never read.
 */
public final class Snapshots {

	public record Row(double tsSeconds, Map<String, double[]> products) {
	}

	private final Path file;

	public Snapshots(Path cacheDir) {
		this.file = cacheDir.resolve("snapshots-v2.jsonl");
	}

	public void append(Map<String, BazaarProduct> products) {
		try {
			Files.createDirectories(file.getParent());
			JsonObject p = new JsonObject();
			for (BazaarProduct product : products.values()) {
				JsonArray arr = new JsonArray();
				arr.add(product.instaBuy);
				arr.add(product.instaSell);
				arr.add(product.offerVolume);
				arr.add(product.bidVolume);
				p.add(product.itemId, arr);
			}
			JsonObject row = new JsonObject();
			row.addProperty("ts", System.currentTimeMillis() / 1000.0);
			row.add("p", p);
			Files.writeString(file, row + "\n", StandardCharsets.UTF_8, StandardOpenOption.CREATE, StandardOpenOption.APPEND);
		} catch (IOException ignored) {
			// snapshots are best-effort
		}
	}

	public List<Row> load() {
		List<Row> rows = new ArrayList<>();
		try {
			if (!Files.exists(file)) {
				return rows;
			}
			for (String line : Files.readAllLines(file, StandardCharsets.UTF_8)) {
				line = line.trim();
				if (line.isEmpty()) {
					continue;
				}
				try {
					JsonObject obj = JsonParser.parseString(line).getAsJsonObject();
					double ts = obj.get("ts").getAsDouble();
					Map<String, double[]> map = new LinkedHashMap<>();
					for (Map.Entry<String, JsonElement> e : obj.getAsJsonObject("p").entrySet()) {
						JsonArray a = e.getValue().getAsJsonArray();
						map.put(e.getKey(), new double[]{
								a.get(0).getAsDouble(), a.get(1).getAsDouble(),
								a.get(2).getAsDouble(), a.get(3).getAsDouble()});
					}
					rows.add(new Row(ts, map));
				} catch (Exception ignored) {
					// skip corrupt line
				}
			}
		} catch (IOException ignored) {
			return rows;
		}
		rows.sort((a, b) -> Double.compare(a.tsSeconds(), b.tsSeconds()));
		return rows;
	}

	/** Lower-bound insta-buys/day from sell-offer volume drops between snapshots. */
	public VelocityInfo velocityEstimate(String itemId, List<Row> rows) {
		if (rows == null || rows.size() < 2) {
			return VelocityInfo.NONE;
		}
		double filled = 0.0;
		Double prevVol = null;
		Double firstTs = null;
		double lastTs = 0.0;
		for (Row row : rows) {
			double[] entry = row.products().get(itemId);
			if (entry == null) {
				prevVol = null;
				continue;
			}
			double vol = entry[2];
			if (firstTs == null) {
				firstTs = row.tsSeconds();
			}
			lastTs = row.tsSeconds();
			if (prevVol != null) {
				filled += Math.max(0.0, prevVol - vol);
			}
			prevVol = vol;
		}
		if (firstTs == null || lastTs <= firstTs) {
			return VelocityInfo.NONE;
		}
		double days = (lastTs - firstTs) / 86400.0;
		if (days < 1.0 / 24.0) {
			return VelocityInfo.NONE;
		}
		return VelocityInfo.of(filled / days, "snapshot");
	}

	/** Median insta-buy price across snapshots (needs >= 3 samples). */
	public Double priceBaseline(String itemId, List<Row> rows) {
		if (rows == null) {
			return null;
		}
		List<Double> prices = new ArrayList<>();
		for (Row row : rows) {
			double[] entry = row.products().get(itemId);
			if (entry != null && entry[0] > 0) {
				prices.add(entry[0]);
			}
		}
		if (prices.size() < 3) {
			return null;
		}
		Collections.sort(prices);
		int mid = prices.size() / 2;
		return prices.size() % 2 == 1 ? prices.get(mid) : (prices.get(mid - 1) + prices.get(mid)) / 2.0;
	}
}
