package com.westcoins.scan;

import com.westcoins.WestCoinsMod;
import com.westcoins.model.BazaarProduct;
import com.westcoins.model.OfferBook;
import com.westcoins.model.Opportunity;
import com.westcoins.model.Recipe;
import com.westcoins.model.VelocityInfo;
import com.westcoins.net.Coflnet;
import com.westcoins.net.HypixelApi;
import com.westcoins.recipes.CostEngine;
import com.westcoins.recipes.NeuBook;
import com.westcoins.scoring.Scoring;
import com.westcoins.store.Snapshots;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.LocalTime;
import java.time.format.DateTimeFormatter;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.function.Consumer;

/** Orchestrates a scan: fetch -> cost -> enrich -> score -> chat lines. */
public final class ScanService {

	private static final int ENRICH_LIMIT = 120;
	/** Batch size used by /westcoins item for the batch-priced craft cost. */
	private static final int ITEM_BATCH_QTY = 16;
	private static final Set<String> SORTS = Set.of("best", "profit", "perday", "margin", "safety", "velocity");
	private static final DateTimeFormatter TIME_FMT = DateTimeFormatter.ofPattern("HH:mm:ss");

	public static final class Params {
		public String sort = "best";
		public double minMargin = 0;
		public double minMarginPct = 0;
		public Double minVelocity = null;
		public Double maxCost = null;
		public int minSafety = 0;
		public String search = null;
		public int qty = 16;
		public int limit = 15;
		public boolean undercut = true;
	}

	private ScanService() {
	}

	public static Params parseArgs(String args) {
		Params p = new Params();
		if (args == null || args.isBlank()) {
			return p;
		}
		for (String token : args.trim().split("\\s+")) {
			if (SORTS.contains(token)) {
				p.sort = token;
				continue;
			}
			if (token.equals("no-undercut")) {
				p.undercut = false;
				continue;
			}
			int eq = token.indexOf('=');
			if (eq <= 0) {
				continue;
			}
			String key = token.substring(0, eq);
			String val = token.substring(eq + 1);
			switch (key) {
				case "min-margin" -> p.minMargin = parseCoins(val);
				case "min-margin-pct" -> p.minMarginPct = parseCoins(val);
				case "min-velocity" -> p.minVelocity = parseCoins(val);
				case "max-cost" -> p.maxCost = parseCoins(val);
				case "min-safety" -> p.minSafety = (int) parseCoins(val);
				case "qty" -> p.qty = Math.max(1, (int) parseCoins(val));
				case "limit" -> p.limit = Math.max(1, (int) parseCoins(val));
				case "search" -> p.search = val;
				default -> {
					// unknown key ignored
				}
			}
		}
		return p;
	}

	/** Parses "1.5m", "100k", "2b", or a plain number. NaN on failure. */
	public static double parseCoins(String s) {
		if (s == null || s.isBlank()) {
			return Double.NaN;
		}
		String t = s.trim().toLowerCase();
		double mult = 1.0;
		if (t.endsWith("k")) {
			mult = 1_000.0;
			t = t.substring(0, t.length() - 1);
		} else if (t.endsWith("m")) {
			mult = 1_000_000.0;
			t = t.substring(0, t.length() - 1);
		} else if (t.endsWith("b")) {
			mult = 1_000_000_000.0;
			t = t.substring(0, t.length() - 1);
		}
		try {
			return Double.parseDouble(t) * mult;
		} catch (NumberFormatException e) {
			return Double.NaN;
		}
	}

	public static String fmtCoins(double x) {
		if (Double.isNaN(x) || Double.isInfinite(x)) {
			return "—";
		}
		String sign = x < 0 ? "-" : "";
		double ax = Math.abs(x);
		if (ax >= 1_000_000_000) {
			return sign + String.format("%.2fb", ax / 1e9);
		}
		if (ax >= 1_000_000) {
			return sign + (ax < 10_000_000 ? String.format("%.2fm", ax / 1e6) : String.format("%.1fm", ax / 1e6));
		}
		if (ax >= 1_000) {
			return sign + String.format("%.1fk", ax / 1e3);
		}
		return sign + String.format("%,.0f", ax);
	}

	public static String fmtNum(double x) {
		if (Double.isNaN(x) || Double.isInfinite(x)) {
			return "—";
		}
		return String.format("%,.0f", x);
	}

	private record Loaded(Map<String, BazaarProduct> products, NeuBook book, CostEngine engine,
			Snapshots snapshots, List<Snapshots.Row> rows, Coflnet coflnet) {
	}

	private static Loaded loadAll(Consumer<String> progress) throws IOException, InterruptedException {
		Path cacheDir = WestCoinsMod.cacheDir();
		Files.createDirectories(cacheDir);
		if (!Files.exists(cacheDir.resolve("neu.zip"))) {
			progress.accept("§7Downloading recipe database (first run only)…");
		}
		Map<String, BazaarProduct> products = HypixelApi.fetchBazaar();
		NeuBook book = NeuBook.load(cacheDir);

		Map<String, Double> insta = new HashMap<>();
		Map<String, Double> patient = new HashMap<>();
		for (BazaarProduct product : products.values()) {
			if (product.instaBuy > 0) {
				insta.put(product.itemId, product.instaBuy);
			}
			if (product.instaSell > 0) {
				patient.put(product.itemId, product.instaSell);
			}
		}
		Map<String, Map<String, Double>> maps = new HashMap<>();
		maps.put("insta", insta);
		maps.put("patient", patient);
		Map<String, OfferBook> offerBooks = new HashMap<>();
		for (BazaarProduct product : products.values()) {
			offerBooks.put(product.itemId, product.costingBook());
		}
		CostEngine engine = new CostEngine(book, maps, offerBooks);

		Snapshots snapshots = new Snapshots(cacheDir);
		List<Snapshots.Row> rows = snapshots.load();
		return new Loaded(products, book, engine, snapshots, rows, new Coflnet(cacheDir));
	}

	private static VelocityInfo resolveVelocity(Loaded ctx, String itemId, Coflnet.Stats stats) {
		if (stats != null && stats.weeklyInstaBuys != null) {
			return VelocityInfo.of(stats.weeklyInstaBuys / 7.0, "coflnet");
		}
		// Hypixel quick_status buyMovingWeek = units bought instantly over 7 days.
		BazaarProduct product = ctx.products().get(itemId);
		if (product != null && product.instaBuysWeek > 0) {
			return VelocityInfo.of(product.instaBuysWeek / 7.0, "bazaar-moving");
		}
		VelocityInfo snap = ctx.snapshots().velocityEstimate(itemId, ctx.rows());
		return snap.known() ? snap : VelocityInfo.NONE;
	}

	private static Double resolveBaseline(Loaded ctx, String itemId, Coflnet.Stats stats) {
		Double snap = ctx.snapshots().priceBaseline(itemId, ctx.rows());
		if (snap != null) {
			return snap;
		}
		// Coflnet "Avg Buy Price" is the offer-side average, the same side as insta-buy.
		return stats != null ? stats.avgBuyPrice : null;
	}

	/** Structured scan outcome (GUI consumes this; chat formatting wraps it). */
	public static final class ScanData {
		public List<Opportunity> opportunities = List.of();
		public int productCount;
		public String fetchedAt = "";
		public String error;
	}

	public static ScanData scanData(Params params, Consumer<String> progress) {
		ScanData data = new ScanData();
		try {
			Loaded ctx = loadAll(progress);
			progress.accept("§7Scoring crafted flips…");

			// margin pre-filter (local maths only), then enrich the shortlist
			List<Opportunity> prelim = Scoring.evaluateAll(ctx.products(), ctx.engine(), ctx.book(),
					Map.of(), Map.of(), params.qty, params.undercut, false);
			prelim = Scoring.filter(prelim, new Scoring.Filters(
					params.minMargin, params.minMarginPct, null, params.maxCost, 0, null));
			prelim.sort((a, b) -> Double.compare(b.marginUnit, a.marginUnit));
			List<Opportunity> shortlist = prelim.subList(0, Math.min(ENRICH_LIMIT, prelim.size()));

			Map<String, VelocityInfo> velocityMap = new HashMap<>();
			Map<String, Double> baselineMap = new HashMap<>();
			int done = 0;
			for (Opportunity opp : shortlist) {
				Coflnet.Stats stats = ctx.coflnet().getStats(opp.itemId);
				velocityMap.put(opp.itemId, resolveVelocity(ctx, opp.itemId, stats));
				Double baseline = resolveBaseline(ctx, opp.itemId, stats);
				if (baseline != null && baseline > 0) {
					baselineMap.put(opp.itemId, baseline);
				}
				if (++done % 40 == 0) {
					progress.accept("§7Checking demand… " + done + " items");
				}
			}

			List<Opportunity> opps = Scoring.evaluateAll(ctx.products(), ctx.engine(), ctx.book(),
					velocityMap, baselineMap, params.qty, params.undercut, false);
			opps = Scoring.filter(opps, new Scoring.Filters(
					params.minMargin, params.minMarginPct, params.minVelocity,
					params.maxCost, params.minSafety, params.search));
			opps = Scoring.sort(opps, params.sort);

			ctx.snapshots().append(ctx.products());

			data.opportunities = opps;
			data.productCount = ctx.products().size();
			data.fetchedAt = LocalTime.now().format(TIME_FMT);
			return data;
		} catch (Exception e) {
			data.error = e.getMessage();
			return data;
		}
	}

	public static List<String> runScan(Params params, Consumer<String> progress) {
		ScanData data = scanData(params, progress);
		if (data.error != null) {
			return List.of("§c[WestCoins] Scan failed: " + data.error
					+ " §7(check your connection, then try again)");
		}
		List<Opportunity> opps = data.opportunities;
		List<String> lines = new ArrayList<>();
		lines.add("§6[WestCoins] §f" + params.sort + " sell-order flips · live prices "
				+ data.fetchedAt + " · " + opps.size() + " matches");
		if (opps.isEmpty()) {
			lines.add("§7No matches. Lower --min-margin, or accumulate data with repeated scans.");
			return lines;
		}
		for (Opportunity o : opps.subList(0, Math.min(params.limit, opps.size()))) {
			lines.add(rowLine(o));
		}
		lines.add("§7/westcoins item <ID> for detail · /westcoins scan sort=profit min-margin=1m");
		return lines;
	}

	private static String rowLine(Opportunity o) {
		String marginColor = o.marginUnit >= 0 ? "§a" : "§c";
		String safeColor = o.safety >= 70 ? "§a" : (o.safety >= 40 ? "§e" : "§c");
		StringBuilder sb = new StringBuilder();
		sb.append("§e").append(o.name);
		sb.append(" §7craft §f").append(fmtCoins(o.craftCost));
		sb.append(" §7margin ").append(marginColor).append(fmtCoins(o.marginUnit));
		sb.append(" §7(").append(String.format("%.0f%%", o.marginPct * 100)).append(')');
		sb.append(" §7buys/day §b").append(fmtNum(o.velocityPerDay));
		if (o.inflation != 1.0) {
			sb.append(" §7infl §f").append(String.format("%.2fx", o.inflation));
		}
		sb.append(" §7safe ").append(safeColor).append(o.safety);
		sb.append(" §7exp/day §a").append(fmtCoins(o.expectedProfitDay));
		sb.append(" §8[").append(o.itemId).append(']');
		return sb.toString();
	}

	public static List<String> runItem(String itemIdRaw, Consumer<String> progress) {
		String itemId = itemIdRaw.toUpperCase();
		try {
			Loaded ctx = loadAll(progress);
			List<String> lines = new ArrayList<>();
			BazaarProduct product = ctx.products().get(itemId);
			lines.add("§6[WestCoins] §f" + ctx.book().displayName(itemId) + " §8[" + itemId + "]");
			if (product == null) {
				lines.add("§7Not currently listed on the bazaar API.");
			} else {
				lines.add("§7Insta-buy §f" + fmtCoins(product.instaBuy) + " §7· insta-sell §f" + fmtCoins(product.instaSell));
				lines.add("§7Open sell offers §f" + fmtNum(product.offerVolume) + " units §7· buy orders §f" + fmtNum(product.bidVolume) + " units");
				lines.add("§7Top offers: §f" + bookLine(product.offerBook) + " §7· top bids: §f" + bookLine(product.bidBook));
			}

			List<Recipe> recipes = ctx.book().recipes.getOrDefault(itemId, List.of());
			if (recipes.isEmpty()) {
				lines.add("§7No crafting recipe in NEU data (dropped/bought item).");
				return lines;
			}
			int qty = ITEM_BATCH_QTY;
			Recipe bestRecipe = null;
			double bestCost = Double.POSITIVE_INFINITY;
			for (Recipe recipe : recipes) {
				double c = ctx.engine().recipeUnitCost(recipe, qty, "insta");
				if (c < bestCost) {
					bestCost = c;
					bestRecipe = recipe;
				}
			}
			if (bestRecipe == null) {
				lines.add("§7Recipe exists but ingredients lack bazaar prices right now.");
				return lines;
			}
			double single = ctx.engine().craftCost(itemId, "insta", 1);
			double buyOnly = ctx.engine().buyOnlyCost(itemId, "insta", 1);
			lines.add("§7Cheapest craft, batch of " + qty + " §f" + fmtCoins(bestCost) + "/unit");
			lines.add("§7Cheapest craft, 1 unit §f" + fmtCoins(single) + "/unit §7· buy every ingredient, 1 unit §f"
					+ fmtCoins(buyOnly) + "/unit");
			long batches = (qty + bestRecipe.outputCount() - 1) / bestRecipe.outputCount();
			lines.add("§7Ingredients for the batch (priced at the depth consumed):");
			for (Map.Entry<String, Integer> ing : bestRecipe.ingredients().entrySet()) {
				long need = ing.getValue() * batches;
				double unit = ctx.engine().unitCost(ing.getKey(), "insta", need);
				lines.add("§8  " + need + "× §f" + ctx.book().displayName(ing.getKey())
						+ " §7@ " + fmtCoins(unit) + "/unit");
			}

			if (product != null && product.instaBuy > 0) {
				double sellMargin = product.instaBuy * (1 - Scoring.BAZAAR_TAX_RATE) - bestCost;
				double instaMargin = product.instaSell * (1 - Scoring.BAZAAR_TAX_RATE) - bestCost;
				Coflnet.Stats stats = ctx.coflnet().getStats(itemId);
				VelocityInfo velocity = resolveVelocity(ctx, itemId, stats);
				Double baseline = resolveBaseline(ctx, itemId, stats);
				lines.add("§7Sell-order margin §a" + fmtCoins(sellMargin)
						+ " §7vs insta-sell §f" + fmtCoins(instaMargin));
				lines.add("§7Velocity §b" + fmtNum(velocity.perDay()) + "/day §7(" + velocity.source() + ")");
				if (baseline != null && baseline > 0) {
					lines.add("§7Baseline §f" + fmtCoins(baseline) + " §7· inflation §f"
							+ String.format("%.2fx", product.instaBuy / baseline));
				}
			}
			return lines;
		} catch (Exception e) {
			return List.of("§c[WestCoins] Lookup failed: " + e.getMessage());
		}
	}

	private static String bookLine(List<BazaarProduct.Level> levels) {
		if (levels == null || levels.isEmpty()) {
			return "—";
		}
		StringBuilder sb = new StringBuilder();
		for (int i = 0; i < Math.min(3, levels.size()); i++) {
			if (i > 0) {
				sb.append(", ");
			}
			sb.append(fmtCoins(levels.get(i).price())).append('×').append(levels.get(i).amount());
		}
		return sb.toString();
	}
}
