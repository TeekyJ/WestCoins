package com.westcoins.recipes;

import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import com.westcoins.model.Recipe;
import com.westcoins.net.Http;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.zip.ZipEntry;
import java.util.zip.ZipInputStream;

/**
 * Recipe book from the NotEnoughUpdates-REPO (items/*.json, downloaded once
 * as a zip from GitHub and cached in the game dir). Each item has an
 * internalname and a recipe grid whose slots look like "POISONOUS_POTATO:32".
 */
public final class NeuBook {

	public static final String NEU_ZIP_URL =
			"https://codeload.github.com/NotEnoughUpdates/NotEnoughUpdates-REPO/zip/refs/heads/master";

	public final Map<String, List<Recipe>> recipes = new LinkedHashMap<>();
	public final Map<String, String> names = new LinkedHashMap<>();

	public static NeuBook load(Path cacheDir) throws IOException, InterruptedException {
		Files.createDirectories(cacheDir);
		Path zipFile = cacheDir.resolve("neu.zip");
		byte[] bytes;
		if (Files.exists(zipFile)) {
			bytes = Files.readAllBytes(zipFile);
		} else {
			bytes = Http.getBytes(NEU_ZIP_URL);
			Files.write(zipFile, bytes);
		}
		return fromZipBytes(bytes);
	}

	public static NeuBook fromZipBytes(byte[] bytes) throws IOException {
		NeuBook book = new NeuBook();
		try (ZipInputStream zin = new ZipInputStream(new ByteArrayInputStream(bytes))) {
			ZipEntry entry;
			byte[] buffer = new byte[8192];
			while ((entry = zin.getNextEntry()) != null) {
				String name = entry.getName();
				if (!name.contains("/items/") || !name.endsWith(".json")) {
					continue;
				}
				StringBuilder sb = new StringBuilder();
				int read;
				while ((read = zin.read(buffer)) != -1) {
					sb.append(new String(buffer, 0, read, StandardCharsets.UTF_8));
				}
				try {
					JsonObject raw = JsonParser.parseString(sb.toString()).getAsJsonObject();
					String stem = name.substring(name.lastIndexOf('/') + 1, name.length() - ".json".length());
					book.addItem(raw, stem);
				} catch (Exception ignored) {
					// skip malformed item file
				}
			}
		}
		return book;
	}

	public void addItem(JsonObject raw, String fallbackId) {
		String itemId = raw.has("internalname") && raw.get("internalname").isJsonPrimitive()
				? raw.get("internalname").getAsString() : fallbackId;
		String name = raw.has("displayname") && raw.get("displayname").isJsonPrimitive()
				? prettify(raw.get("displayname").getAsString(), itemId) : itemId;
		names.putIfAbsent(itemId, name);

		if (!raw.has("recipe")) {
			return;
		}
		JsonElement recipeEl = raw.get("recipe");
		List<String> tokens = new ArrayList<>();
		if (recipeEl.isJsonObject()) {
			for (JsonElement v : recipeEl.getAsJsonObject().entrySet().stream().map(Map.Entry::getValue).toList()) {
				tokens.add(v.isJsonPrimitive() ? v.getAsString() : "");
			}
		} else if (recipeEl.isJsonArray()) {
			for (JsonElement v : recipeEl.getAsJsonArray()) {
				tokens.add(v.isJsonPrimitive() ? v.getAsString() : "");
			}
		} else {
			return;
		}

		Map<String, Integer> counts = new LinkedHashMap<>();
		for (String token : tokens) {
			String[] parsed = parseIngredientToken(token);
			if (parsed == null) {
				continue;
			}
			counts.merge(parsed[0], Integer.parseInt(parsed[1]), Integer::sum);
		}
		if (counts.isEmpty()) {
			return;
		}

		int outputCount = 1;
		for (String key : new String[]{"output_amount", "recipeoutputamount", "amount"}) {
			if (raw.has(key) && raw.get(key).isJsonPrimitive()) {
				try {
					int v = raw.get(key).getAsInt();
					if (v > 0) {
						outputCount = v;
						break;
					}
				} catch (NumberFormatException ignored) {
				}
			}
		}
		recipes.computeIfAbsent(itemId, k -> new ArrayList<>())
				.add(new Recipe(itemId, outputCount, counts));
	}

	/** Parses one recipe slot token like "POISONOUS_POTATO:32" -> [id, count]. */
	static String[] parseIngredientToken(String token) {
		if (token == null || token.isBlank()) {
			return null;
		}
		token = token.trim();
		if (token.isEmpty()) {
			return null;
		}
		String[] parts = token.split(":");
		int count = 1;
		if (parts.length >= 2 && parts[parts.length - 1].matches("\\d+")) {
			count = Integer.parseInt(parts[parts.length - 1]);
			String[] idParts = new String[parts.length - 1];
			System.arraycopy(parts, 0, idParts, 0, idParts.length);
			parts = idParts;
		}
		String itemId = String.join(":", parts);
		if (itemId.startsWith("minecraft:")) {
			itemId = itemId.substring("minecraft:".length()).toUpperCase();
		}
		return new String[]{itemId, String.valueOf(count)};
	}

	public static String prettify(String rawName, String fallback) {
		if (rawName == null) {
			return fallback;
		}
		String name = rawName.replaceAll("§.", "").replaceAll("&[0-9a-fk-or]", "").trim();
		return name.isEmpty() ? fallback : name;
	}

	public String displayName(String itemId) {
		String name = names.get(itemId);
		if (name != null) {
			return name;
		}
		StringBuilder sb = new StringBuilder();
		for (String part : itemId.split("_")) {
			if (!part.isEmpty()) {
				if (sb.length() > 0) {
					sb.append(' ');
				}
				sb.append(Character.toUpperCase(part.charAt(0)));
				if (part.length() > 1) {
					sb.append(part.substring(1).toLowerCase());
				}
			}
		}
		return sb.toString();
	}
}
