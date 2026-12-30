package com.westcoins;

import com.westcoins.command.WestCoinsCommands;
import net.fabricmc.api.ClientModInitializer;
import net.fabricmc.fabric.api.client.event.lifecycle.v1.ClientTickEvents;
import net.minecraft.client.Minecraft;
import net.minecraft.network.chat.Component;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.util.List;
import java.util.concurrent.ConcurrentLinkedQueue;

/**
 * Client entrypoint. Commands run scans on background threads; finished chat
 * lines queue here and flush on the client tick (same pattern as the
 * SlayerRngClient message handling).
 */
public final class WestCoinsClient implements ClientModInitializer {

	public static final Logger LOGGER = LoggerFactory.getLogger("westcoins");

	private final ConcurrentLinkedQueue<Component> pending = new ConcurrentLinkedQueue<>();

	@Override
	public void onInitializeClient() {
		WestCoinsCommands.register(this);
		ClientTickEvents.END_CLIENT_TICK.register(this::drain);
	}

	public void enqueueLines(List<String> lines) {
		for (String line : lines) {
			pending.add(Component.literal(line));
		}
	}

	private void drain(Minecraft mc) {
		Component line;
		while ((line = pending.poll()) != null) {
			try {
				mc.gui.hud.getChat().addServerSystemMessage(line);
			} catch (Exception e) {
				LOGGER.error("Failed to post WestCoins chat line", e);
			}
		}
	}
}
