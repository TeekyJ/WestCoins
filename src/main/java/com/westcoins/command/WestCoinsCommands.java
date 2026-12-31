package com.westcoins.command;

import com.mojang.brigadier.arguments.StringArgumentType;
import com.westcoins.WestCoinsClient;
import com.westcoins.scan.ScanService;
import com.westcoins.ui.WestCoinsScreen;
import net.fabricmc.fabric.api.client.command.v2.ClientCommandRegistrationCallback;
import net.fabricmc.fabric.api.client.command.v2.FabricClientCommandSource;
import net.minecraft.client.Minecraft;
import net.minecraft.network.chat.Component;

import java.util.List;
import java.util.concurrent.CompletableFuture;

import static net.fabricmc.fabric.api.client.command.v2.ClientCommands.argument;
import static net.fabricmc.fabric.api.client.command.v2.ClientCommands.literal;

/** /westcoins commands. Scans run off-thread; results are queued to chat. */
public final class WestCoinsCommands {

	private static final String HELP =
			"/westcoins opens the GUI · /westcoins scan [sort] [key=value...] (chat) · /westcoins item <ITEM_ID> · /westcoins help"
					+ " — sorts: best profit perday margin safety velocity;"
					+ " filters: min-margin=1m min-margin-pct=0.25 min-velocity=100 max-cost=50m min-safety=60 qty=16 limit=15 search=text no-undercut";

	private final WestCoinsClient client;

	private WestCoinsCommands(WestCoinsClient client) {
		this.client = client;
	}

	public static void register(WestCoinsClient client) {
		new WestCoinsCommands(client).register0();
	}

	private void register0() {
		ClientCommandRegistrationCallback.EVENT.register((dispatcher, registry) -> dispatcher.register(
				literal("westcoins")
						.executes(c -> {
							Minecraft client = c.getSource().getClient();
							// Commands run on the dispatch thread; swap screens on the
							// client thread (26.x requires schedule + setScreenAndShow).
							client.schedule(() -> client.setScreenAndShow(new WestCoinsScreen()));
							return 1;
						})
						.then(literal("help").executes(c -> {
							client.enqueueLines(List.of("§6[WestCoins] §f" + HELP));
							return 1;
						}))
						.then(literal("scan")
								.executes(c -> scan(c.getSource(), ""))
								.then(argument("args", StringArgumentType.greedyString())
										.executes(c -> scan(c.getSource(), StringArgumentType.getString(c, "args")))))
						.then(literal("item")
								.then(argument("id", StringArgumentType.word())
										.executes(c -> item(c.getSource(), StringArgumentType.getString(c, "id")))))
		));
	}

	private int scan(FabricClientCommandSource source, String args) {
		ScanService.Params params = ScanService.parseArgs(args);
		source.sendFeedback(Component.literal("§6[WestCoins] §fScanning live bazaar…"));
		CompletableFuture.runAsync(() -> {
			List<String> lines = ScanService.runScan(params, line -> client.enqueueLines(List.of(line)));
			client.enqueueLines(lines);
		});
		return 1;
	}

	private int item(FabricClientCommandSource source, String itemId) {
		source.sendFeedback(Component.literal("§6[WestCoins] §fLooking up " + itemId.toUpperCase() + "…"));
		CompletableFuture.runAsync(() -> {
			List<String> lines = ScanService.runItem(itemId, line -> client.enqueueLines(List.of(line)));
			client.enqueueLines(lines);
		});
		return 1;
	}
}
