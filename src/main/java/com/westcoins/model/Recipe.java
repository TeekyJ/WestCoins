package com.westcoins.model;

import java.util.Map;

/** A single crafting recipe: output item + aggregated ingredients. */
public record Recipe(String outputId, int outputCount, Map<String, Integer> ingredients) {
}
