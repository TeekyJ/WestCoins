package com.westcoins.ui;

import com.westcoins.model.Opportunity;
import com.westcoins.scan.ScanService;
import com.westcoins.scoring.Scoring;
import net.minecraft.client.gui.GuiGraphicsExtractor;
import net.minecraft.client.gui.screens.Screen;
import net.minecraft.client.input.CharacterEvent;
import net.minecraft.client.input.KeyEvent;
import net.minecraft.client.input.MouseButtonEvent;
import net.minecraft.network.chat.Component;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CompletableFuture;

/**
 * WestCoins main window, opened by bare /westcoins.
 *
 * Custom-drawn with GuiGraphicsExtractor (same idioms as the Slayer RNG case
 * screen): panel over the vanilla blurred background, sort buttons, a live
 * search box, a safety filter, scrollable result rows, and a detail block
 * for the selected row. Scans run in the background (ScanService.scanData);
 * sorting/filtering is instant and local — only the Refresh button refetches.
 */
public final class WestCoinsScreen extends Screen {

	private static final int GOLD = 0xFFFFD700;
	private static final int TEXT = 0xFFE8EAF0;
	private static final int DIM = 0xFF9AA1AF;
	private static final int GREEN = 0xFF55FF55;
	private static final int YELLOW = 0xFFFFFF55;
	private static final int RED = 0xFFFF5555;
	private static final int PANEL_BG = 0xF211141B;
	private static final int PANEL_LINE = 0xFF3A3F4E;
	private static final int ROW_ALT = 0x33000000;
	private static final int ROW_HOVER = 0x26FFFFFF;
	private static final int ROW_SEL = 0x2EFFD700;
	private static final int BTN_BG = 0xFF1D2030;
	private static final int BTN_BG_HOVER = 0xFF2A2E3B;
	private static final int BTN_BG_ACTIVE = 0xFF7A6218;

	private static final int ROW_H = 13;
	private static final int KEY_ESCAPE = 256;
	private static final int KEY_BACKSPACE = 259;
	private static final int KEY_ENTER = 257;
	private static final int KEY_ENTER_PAD = 335;
	private static final int KEY_UP = 265;
	private static final int KEY_DOWN = 264;

	private static final String[][] SORT_BUTTONS = {
			{"best", "Best"},
			{"profit", "Profit"},
			{"perday", "/day"},
			{"margin", "Margin"},
			{"safety", "Safety"},
			{"velocity", "Buys"},
	};

	// Shared across screen instances: reopening shows the last result instantly
	// and reuses an in-flight scan instead of starting a duplicate.
	private static volatile CompletableFuture<ScanService.ScanData> sharedFuture;
	private static volatile ScanService.ScanData lastData;
	private static volatile String sharedStatus = "";

	private volatile List<Opportunity> all = List.of();
	private volatile String fetchedAt = "";
	private volatile int productCount;
	private volatile String error;
	private volatile boolean scanning;
	private CompletableFuture<ScanService.ScanData> future;
	private boolean kicked;

	private String sort = "best";
	private int safetyFilter; // 0 = all, else minimum safety
	private String search = "";
	private boolean searchFocused;
	private int scrollTop;
	private String selectedId;

	private volatile List<Opportunity> viewCache = List.of();

	// Geometry, recomputed every frame (same pattern as CaseScreen).
	private int panelX, panelY, panelW, panelH;
	private int rowsTop, rowsBottom;
	private int[] refreshRect;
	private int[] safetyRect;
	private int[] searchRect;
	private final Map<String, int[]> sortRects = new LinkedHashMap<>();

	public WestCoinsScreen() {
		super(Component.literal("WestCoins"));
	}

	@Override
	public boolean isPauseScreen() {
		return false;
	}

	@Override
	public void extractBackground(GuiGraphicsExtractor g, int mouseX, int mouseY, float partialTick) {
		super.extractBackground(g, mouseX, mouseY, partialTick);
		g.fill(0, 0, width, height, 0x38000000);
	}

	// ------------------------------------------------------------ scan lifecycle

	private void startScan() {
		if (sharedFuture != null && !sharedFuture.isDone()) {
			future = sharedFuture;
			scanning = true;
			return;
		}
		scanning = true;
		error = null;
		sharedStatus = "Fetching bazaar prices…";
		ScanService.Params params = new ScanService.Params();
		sharedFuture = CompletableFuture.supplyAsync(() ->
				ScanService.scanData(params, line -> sharedStatus = line.replaceAll("§.", "")));
		future = sharedFuture;
	}

	private void applyData(ScanService.ScanData data) {
		all = data.opportunities;
		fetchedAt = data.fetchedAt;
		productCount = data.productCount;
	}

	@Override
	public void tick() {
		if (!kicked) {
			kicked = true;
			if (lastData != null && lastData.error == null) {
				applyData(lastData);
			}
			startScan();
		}
		if (future != null && future.isDone()) {
			ScanService.ScanData data = null;
			try {
				data = future.get();
			} catch (Exception ignored) {
				// handled below as interrupted scan
			}
			future = null;
			scanning = false;
			if (data == null) {
				error = "Scan interrupted — press Scan to retry";
			} else if (data.error != null) {
				error = data.error;
			} else {
				applyData(data);
				lastData = data;
				error = null;
			}
			clampScroll();
		}
		super.tick();
	}

	// ------------------------------------------------------------ view pipeline

	private List<Opportunity> computeView() {
		String q = search.trim().toLowerCase();
		List<Opportunity> view = new ArrayList<>();
		for (Opportunity o : all) {
			if (o.safety < safetyFilter) {
				continue;
			}
			if (!q.isEmpty()
					&& !o.itemId.toLowerCase().contains(q)
					&& !o.name.toLowerCase().contains(q)) {
				continue;
			}
			view.add(o);
		}
		return Scoring.sort(view, sort);
	}

	private int visibleRows() {
		return Math.max(1, (rowsBottom - rowsTop) / ROW_H);
	}

	private void clampScroll() {
		int max = Math.max(0, viewCache.size() - visibleRows());
		scrollTop = Math.max(0, Math.min(max, scrollTop));
	}

	private Opportunity findSelected() {
		if (selectedId == null) {
			return null;
		}
		for (Opportunity o : all) {
			if (o.itemId.equals(selectedId)) {
				return o;
			}
		}
		return null;
	}

	private void moveSelection(int dir) {
		List<Opportunity> view = viewCache;
		if (view.isEmpty()) {
			return;
		}
		int idx = -1;
		for (int i = 0; i < view.size(); i++) {
			if (view.get(i).itemId.equals(selectedId)) {
				idx = i;
				break;
			}
		}
		idx = idx < 0 ? (dir > 0 ? 0 : view.size() - 1)
				: Math.max(0, Math.min(view.size() - 1, idx + dir));
		selectedId = view.get(idx).itemId;
		int vis = visibleRows();
		if (idx < scrollTop) {
			scrollTop = idx;
		} else if (idx >= scrollTop + vis) {
			scrollTop = idx - vis + 1;
		}
	}

	// ------------------------------------------------------------ rendering

	@Override
	public void extractRenderState(GuiGraphicsExtractor g, int mouseX, int mouseY, float partialTick) {
		panelW = Math.min(640, Math.max(220, width - 16));
		panelH = Math.min(360, Math.max(150, height - 16));
		panelX = (width - panelW) / 2;
		panelY = (height - panelH) / 2;
		int contentL = panelX + 10;
		int contentR = panelX + panelW - 10;

		List<Opportunity> view = computeView();
		viewCache = view;
		clampScroll();

		Opportunity selected = findSelected();
		int detailH = selected != null ? 56 : 0;
		int footerY = panelY + panelH - 16;
		rowsTop = panelY + 62;
		rowsBottom = footerY - 4 - (detailH > 0 ? detailH + 4 : 0);

		// Panel
		g.fill(panelX, panelY, panelX + panelW, panelY + panelH, PANEL_BG);
		g.outline(panelX, panelY, panelW, panelH, PANEL_LINE);
		g.fill(panelX + 1, panelY + 1, panelX + panelW - 1, panelY + 3, GOLD);

		// Title + status
		textLeft(g, "WestCoins", contentL, panelY + 8, GOLD);
		String headRight = scanning
				? sharedStatus
				: (error != null ? "Scan failed — press Scan"
						: "Live " + fetchedAt + " · " + ScanService.fmtNum(productCount) + " products");
		textRight(g, headRight, contentR, panelY + 8, error != null && !scanning ? RED : DIM);

		// Controls row
		int cy = panelY + 24;
		sortRects.clear();
		refreshRect = new int[]{contentL, cy, 66, 14};
		button(g, refreshRect, scanning ? "Scanning…" : "Scan", false, hover(mouseX, mouseY, refreshRect), mouseX, mouseY);

		int bx = contentL + 66 + 8;
		for (String[] sb : SORT_BUTTONS) {
			int bw = font.width(sb[1]) + 12;
			int[] rect = new int[]{bx, cy, bw, 14};
			sortRects.put(sb[0], rect);
			button(g, rect, sb[1], sort.equals(sb[0]), hover(mouseX, mouseY, rect), mouseX, mouseY);
			bx += bw + 4;
		}
		String safeLabel = safetyFilter == 0 ? "Safe: All" : "Safe: " + safetyFilter + "+";
		safetyRect = new int[]{bx, cy, font.width(safeLabel) + 12, 14};
		button(g, safetyRect, safeLabel, safetyFilter > 0, hover(mouseX, mouseY, safetyRect), mouseX, mouseY);
		bx += safetyRect[2] + 8;

		int searchW = Math.max(50, Math.min(170, contentR - bx));
		searchRect = new int[]{contentR - searchW, cy, searchW, 14};
		drawSearch(g, mouseX, mouseY);

		// Column headers
		Cols cols = cols(contentL, contentR);
		int hy = panelY + 46;
		g.fill(contentL, hy + 10, contentR, hy + 11, PANEL_LINE);
		textLeft(g, "Item", cols.itemL, hy, DIM);
		textRight(g, "Craft", cols.craftR, hy, DIM);
		textRight(g, "Margin", cols.marginR, hy, DIM);
		textRight(g, "%", cols.pctR, hy, DIM);
		textRight(g, "Buys/day", cols.buysR, hy, DIM);
		textRight(g, "Infl", cols.inflR, hy, DIM);
		textRight(g, "Safe", cols.safeR, hy, DIM);
		textRight(g, "Exp/day", cols.expR, hy, DIM);

		// Rows
		g.enableScissor(panelX + 4, rowsTop, panelX + panelW - 4, rowsBottom);
		int vis = visibleRows();
		if (!view.isEmpty()) {
			int end = Math.min(view.size(), scrollTop + vis);
			for (int i = scrollTop; i < end; i++) {
				int ry = rowsTop + (i - scrollTop) * ROW_H;
				Opportunity o = view.get(i);
				boolean isSel = o.itemId.equals(selectedId);
				boolean hov = mouseX >= contentL && mouseX <= contentR && mouseY >= ry && mouseY < ry + ROW_H;
				if (isSel) {
					g.fill(contentL - 2, ry, contentR + 2, ry + ROW_H, ROW_SEL);
					g.fill(contentL - 2, ry, contentL, ry + ROW_H, GOLD);
				} else if (hov) {
					g.fill(contentL - 2, ry, contentR + 2, ry + ROW_H, ROW_HOVER);
				} else if ((i & 1) == 1) {
					g.fill(contentL - 2, ry, contentR + 2, ry + ROW_H, ROW_ALT);
				}
				drawRow(g, o, ry, cols, isSel);
			}
		} else {
			String msg;
			int col = DIM;
			if (scanning) {
				int dots = (int) ((System.currentTimeMillis() / 500) % 4);
				msg = "Scanning live bazaar" + ".".repeat(dots);
			} else if (error != null) {
				msg = "Scan failed: " + error;
				col = RED;
			} else {
				msg = "No matches — clear the search or lower the Safety filter";
			}
			g.centeredText(font, fit(msg, panelW - 40), panelX + panelW / 2, rowsTop + 18, col);
			if (scanning && !sharedStatus.isEmpty()) {
				g.centeredText(font, fit(sharedStatus, panelW - 40), panelX + panelW / 2, rowsTop + 32, DIM);
			}
		}
		g.disableScissor();

		// Scrollbar
		if (view.size() > vis) {
			int trackH = rowsBottom - rowsTop;
			int thumbH = Math.max(10, trackH * vis / view.size());
			int maxTop = Math.max(1, view.size() - vis);
			int thumbY = rowsTop + (trackH - thumbH) * scrollTop / maxTop;
			int sbx = panelX + panelW - 5;
			g.fill(sbx, rowsTop, sbx + 3, rowsBottom, 0xFF232634);
			g.fill(sbx, thumbY, sbx + 3, thumbY + thumbH, 0xFF6B7280);
		}

		// Detail block
		if (selected != null) {
			int dy = rowsBottom + 4;
			g.fill(contentL - 2, dy, contentR + 2, dy + detailH, 0xFF0D0F16);
			g.outline(contentL - 2, dy, contentR - contentL + 4, detailH, PANEL_LINE);
			List<String> lines = detailLines(selected);
			for (int i = 0; i < lines.size(); i++) {
				textLeft(g, lines.get(i), contentL + 4, dy + 5 + i * 11,
						i == 0 ? GOLD : TEXT);
			}
		}

		// Footer hint
		g.fill(contentL, footerY - 2, contentR, footerY - 1, PANEL_LINE);
		textLeft(g, "Click a row for detail · wheel / ↑↓ to browse · type to search · Esc closes",
				contentL, footerY + 3, DIM);
		textRight(g, view.size() + " shown", contentR, footerY + 3, DIM);
	}

	private record Cols(int itemL, int craftR, int marginR, int pctR, int buysR, int inflR, int safeR, int expR) {
	}

	private Cols cols(int contentL, int contentR) {
		int gap = 8;
		int expR = contentR;
		int safeR = expR - 58 - gap;
		int inflR = safeR - 30 - gap;
		int buysR = inflR - 36 - gap;
		int pctR = buysR - 50 - gap;
		int marginR = pctR - 34 - gap;
		int craftR = marginR - 58 - gap;
		return new Cols(contentL, craftR, marginR, pctR, buysR, inflR, safeR, expR);
	}

	private void drawRow(GuiGraphicsExtractor g, Opportunity o, int ry, Cols cols, boolean isSel) {
		int ty = ry + 2;
		int nameCol = isSel ? GOLD : TEXT;
		String name = fit(o.name, Math.max(20, cols.craftR - 8 - cols.itemL - font.width("Margin")));
		// Name must not bleed into the Craft column: fit against the craft column's left edge.
		name = fit(o.name, Math.max(20, (cols.craftR - 54) - 8 - cols.itemL));
		textLeft(g, name, cols.itemL, ty, nameCol);
		textRight(g, ScanService.fmtCoins(o.craftCost), cols.craftR, ty, TEXT);
		textRight(g, ScanService.fmtCoins(o.marginUnit), cols.marginR, ty,
				o.marginUnit >= 0 ? GREEN : RED);
		textRight(g, String.format("%.0f%%", o.marginPct * 100), cols.pctR, ty,
				o.marginPct >= 0.1 ? GREEN : TEXT);
		textRight(g, ScanService.fmtNum(o.velocityPerDay), cols.buysR, ty, TEXT);
		String infl = Double.isNaN(o.baselinePrice) ? "—" : String.format("%.2fx", o.inflation);
		textRight(g, infl, cols.inflR, ty, o.inflation > 1.25 ? YELLOW : TEXT);
		int safeCol = o.safety >= 70 ? GREEN : (o.safety >= 40 ? YELLOW : RED);
		textRight(g, String.valueOf(o.safety), cols.safeR, ty, safeCol);
		textRight(g, ScanService.fmtCoins(o.expectedProfitDay), cols.expR, ty, GREEN);
	}

	private List<String> detailLines(Opportunity o) {
		List<String> lines = new ArrayList<>();
		lines.add(o.name + "  [" + o.itemId + "]");
		lines.add("Craft " + ScanService.fmtCoins(o.craftCost)
				+ "  →  Sell order " + ScanService.fmtCoins(o.sellPrice)
				+ "  ·  margin " + ScanService.fmtCoins(o.marginUnit)
				+ " (" + String.format("%.1f%%", o.marginPct * 100) + ")"
				+ "  ·  Exp " + ScanService.fmtCoins(o.expectedProfitDay) + "/day");
		lines.add("Insta-sell " + ScanService.fmtCoins(o.instaSellPrice)
				+ " (margin " + ScanService.fmtCoins(o.instaMarginUnit) + ")"
				+ "  ·  Buys/day " + ScanService.fmtNum(o.velocityPerDay) + " (" + o.velocitySource + ")");
		StringBuilder extra = new StringBuilder();
		extra.append("Depth ahead ").append(ScanService.fmtNum(o.depthAhead));
		if (!Double.isNaN(o.baselinePrice)) {
			extra.append("  ·  Baseline ").append(ScanService.fmtCoins(o.baselinePrice))
					.append(" (infl ").append(String.format("%.2fx", o.inflation)).append(')');
		}
		if (!Double.isNaN(o.daysToClear)) {
			extra.append("  ·  ").append(o.qtyAssumed).append(" units clear in ~")
					.append(String.format("%.1fd", o.daysToClear));
		}
		extra.append("  ·  Safety ").append(o.safety)
				.append("  ·  Confidence ").append(String.format("%.2f", o.confidence));
		lines.add(extra.toString());
		return lines;
	}

	private void drawSearch(GuiGraphicsExtractor g, int mouseX, int mouseY) {
		int[] r = searchRect;
		boolean hov = hover(mouseX, mouseY, r);
		int bg = searchFocused ? 0xFF262B3D : 0xFF191C28;
		g.fill(r[0], r[1], r[0] + r[2], r[1] + r[3], bg);
		g.outline(r[0], r[1], r[2], r[3], searchFocused ? GOLD : (hov ? 0xFF6B7280 : PANEL_LINE));
		String shown;
		int col;
		if (search.isEmpty() && !searchFocused) {
			shown = "Search items…";
			col = DIM;
		} else {
			shown = fitTail(search, r[2] - 10);
			col = TEXT;
		}
		textLeft(g, shown, r[0] + 4, r[1] + 3, col);
		if (searchFocused && (System.currentTimeMillis() / 530) % 2 == 0) {
			int cx = r[0] + 4 + font.width(shown) + 1;
			if (cx < r[0] + r[2] - 2) {
				g.fill(cx, r[1] + 3, cx + 1, r[1] + 11, GOLD);
			}
		}
	}

	private void button(GuiGraphicsExtractor g, int[] r, String label, boolean active, boolean hov,
			int mouseX, int mouseY) {
		int bg = active ? BTN_BG_ACTIVE : (hov ? BTN_BG_HOVER : BTN_BG);
		g.fill(r[0], r[1], r[0] + r[2], r[1] + r[3], bg);
		g.outline(r[0], r[1], r[2], r[3], active ? GOLD : PANEL_LINE);
		g.centeredText(font, label, r[0] + r[2] / 2, r[1] + 3, active ? 0xFFFFE9A8 : 0xFFC8CDD8);
	}

	// ------------------------------------------------------------ input

	@Override
	public boolean mouseClicked(MouseButtonEvent event, boolean doubleClick) {
		if (event.button() != 0) {
			return super.mouseClicked(event, doubleClick);
		}
		double mx = event.x();
		double my = event.y();
		if (inRect(searchRect, mx, my)) {
			searchFocused = true;
			return true;
		}
		searchFocused = false;
		if (inRect(refreshRect, mx, my)) {
			if (!scanning) {
				startScan();
			}
			return true;
		}
		for (Map.Entry<String, int[]> e : sortRects.entrySet()) {
			if (inRect(e.getValue(), mx, my)) {
				sort = e.getKey();
				scrollTop = 0;
				return true;
			}
		}
		if (inRect(safetyRect, mx, my)) {
			safetyFilter = safetyFilter == 0 ? 60 : (safetyFilter == 60 ? 80 : 0);
			scrollTop = 0;
			return true;
		}
		if (my >= rowsTop && my < rowsBottom) {
			int idx = (int) ((my - rowsTop) / ROW_H) + scrollTop;
			List<Opportunity> view = viewCache;
			if (idx >= 0 && idx < view.size()) {
				selectedId = view.get(idx).itemId;
				return true;
			}
		}
		return super.mouseClicked(event, doubleClick);
	}

	@Override
	public boolean mouseScrolled(double mouseX, double mouseY, double scrollX, double scrollY) {
		int max = Math.max(0, viewCache.size() - visibleRows());
		scrollTop = Math.max(0, Math.min(max, scrollTop - (int) scrollY * 3));
		return true;
	}

	@Override
	public boolean keyPressed(KeyEvent event) {
		int key = event.key();
		if (searchFocused) {
			if (key == KEY_ESCAPE) {
				searchFocused = false;
				return true;
			}
			if (key == KEY_BACKSPACE) {
				if (!search.isEmpty()) {
					search = search.substring(0, search.length() - 1);
					scrollTop = 0;
				}
				return true;
			}
			if (key == KEY_ENTER || key == KEY_ENTER_PAD) {
				searchFocused = false;
				return true;
			}
			if (key == KEY_DOWN) {
				moveSelection(1);
				return true;
			}
			if (key == KEY_UP) {
				moveSelection(-1);
				return true;
			}
			return true; // swallow other keys while typing (chars arrive via charTyped)
		}
		if (key == KEY_DOWN) {
			moveSelection(1);
			return true;
		}
		if (key == KEY_UP) {
			moveSelection(-1);
			return true;
		}
		return super.keyPressed(event);
	}

	@Override
	public boolean charTyped(CharacterEvent event) {
		if (searchFocused) {
			String s = event.codepointAsString();
			if (s != null && !s.isEmpty() && s.charAt(0) >= 32 && s.charAt(0) != 127) {
				search += s;
				scrollTop = 0;
			}
			return true;
		}
		return super.charTyped(event);
	}

	// ------------------------------------------------------------ small helpers

	private static boolean inRect(int[] r, double x, double y) {
		return r != null && x >= r[0] && x < r[0] + r[2] && y >= r[1] && y < r[1] + r[3];
	}

	private static boolean hover(int mouseX, int mouseY, int[] r) {
		return inRect(r, mouseX, mouseY);
	}

	private void textLeft(GuiGraphicsExtractor g, String s, int x, int y, int color) {
		g.centeredText(font, s, x + font.width(s) / 2, y, color);
	}

	private void textRight(GuiGraphicsExtractor g, String s, int rightX, int y, int color) {
		g.centeredText(font, s, rightX - font.width(s) / 2, y, color);
	}

	/** Truncates from the end so the string fits maxWidth pixels. */
	private String fit(String s, int maxWidth) {
		if (font.width(s) <= maxWidth || s.length() <= 1) {
			return s;
		}
		int end = s.length();
		while (end > 1 && font.width(s.substring(0, end)) > maxWidth) {
			end--;
		}
		return s.substring(0, end);
	}

	/** Keeps the tail of the string (for the search box). */
	private String fitTail(String s, int maxWidth) {
		if (font.width(s) <= maxWidth || s.length() <= 1) {
			return s;
		}
		int start = 0;
		while (start < s.length() - 1 && font.width(s.substring(start)) > maxWidth) {
			start++;
		}
		return s.substring(start);
	}
}
