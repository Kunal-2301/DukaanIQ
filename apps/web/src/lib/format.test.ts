import { describe, expect, it } from "vitest";
import { dayStartUtc, pct, shiftDate } from "./format";

describe("dayStartUtc", () => {
  it("finds midnight in India (UTC+5:30)", () => {
    expect(dayStartUtc("2026-12-04", "Asia/Kolkata")).toBe("2026-12-03T18:30:00.000Z");
  });
  it("handles zones behind UTC and daylight saving", () => {
    expect(dayStartUtc("2026-07-01", "America/New_York")).toBe("2026-07-01T04:00:00.000Z");
    expect(dayStartUtc("2026-01-01", "America/New_York")).toBe("2026-01-01T05:00:00.000Z");
  });
});

describe("small formatters", () => {
  it("shifts calendar dates across month ends", () => {
    expect(shiftDate("2026-03-01", -1)).toBe("2026-02-28");
  });
  it("signs percentages", () => {
    expect(pct("12.345")).toBe("+12.3%");
    expect(pct(-4)).toBe("−4.0%");
    expect(pct(null)).toBe("—");
  });
});
