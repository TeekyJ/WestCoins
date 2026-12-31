package com.westcoins;

import net.fabricmc.loader.api.FabricLoader;

import java.nio.file.Path;

/** Shared constants and filesystem locations for WestCoins. */
public final class WestCoinsMod {
	public static final String MOD_ID = "westcoins";
	public static final String VERSION = "0.1.0";

	private WestCoinsMod() {
	}

	/** <gameDir>/westcoins — caches (NEU zip, Coflnet stats, snapshots) live here. */
	public static Path cacheDir() {
		Path dir = FabricLoader.getInstance().getGameDir().resolve("westcoins");
		return dir;
	}
}
