import { describe, expect, it } from "vitest";

import { formatDuration, formatPercent, formatUsd, niceTicks, shortDay } from "./format";

describe("format", () => {
  it("formats durations compactly", () => {
    expect(formatDuration(42)).toBe("42 s");
    expect(formatDuration(37 * 60)).toBe("37 min");
    expect(formatDuration(12 * 3600 + 5 * 60)).toBe("12 h 5 min");
    expect(formatDuration(51 * 3600)).toBe("2 d 3 h");
    expect(formatDuration(null)).toBe("—");
  });

  it("formats percentages and dollars per locale", () => {
    expect(formatPercent(0.722, "en")).toBe("72%");
    expect(formatPercent(0.722, "fr")).toMatch(/^72\s%$/);
    expect(formatUsd("0.00293", "en")).toBe("$0.0029");
    expect(formatPercent(null, "en")).toBe("—");
  });

  it("builds nice axis ticks", () => {
    expect(niceTicks(58)).toEqual([0, 20, 40, 60]);
    expect(niceTicks(1)).toEqual([0, 0.25, 0.5, 0.75, 1]);
    expect(niceTicks(0)).toEqual([0, 1]);
  });

  it("formats axis days", () => {
    expect(shortDay("2026-11-30")).toBe("30/11");
  });
});
