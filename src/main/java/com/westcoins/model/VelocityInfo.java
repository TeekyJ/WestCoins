package com.westcoins.model;

/** Estimated insta-buy throughput for one item. perDay is NaN when unknown. */
public record VelocityInfo(double perDay, String source) {

	public static final VelocityInfo NONE = new VelocityInfo(Double.NaN, "none");

	public boolean known() {
		return !Double.isNaN(perDay);
	}

	public static VelocityInfo of(double perDay, String source) {
		return new VelocityInfo(perDay, source);
	}
}
