package com.westcoins.model;

/** A scored bazaar crafted-flip candidate (fields filled by Scoring). */
public final class Opportunity {
	public String itemId;
	public String name;
	public String source = "bazaar";
	public double craftCost;
	public double craftCostPatient = Double.NaN;
	public double sellPrice;
	public double instaSellPrice;
	public double marginUnit;
	public double marginPct;
	public double instaMarginUnit;
	public double velocityPerDay = Double.NaN;
	public String velocitySource = "none";
	public double inflation = 1.0;
	public double baselinePrice = Double.NaN;
	public int depthAhead;
	public int qtyAssumed = 16;
	public double expectedUnitsDay;
	public double expectedProfitDay;
	public double expectedProfitHour;
	public double daysToClear = Double.NaN;
	public int safety;
	public double score;
	public double confidence;
}
