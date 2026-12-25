import { describe, expect, it } from "vitest";
import { formatMoney, safeMoney, shortIds, stateLabel, timeAgo } from "./format";

describe("formatMoney", () => {
  it("groups thousands and pads cents", () => {
    expect(formatMoney("1234567.5")).toBe("$1,234,567.50");
    expect(formatMoney("2600.00")).toBe("$2,600.00");
    expect(formatMoney("0")).toBe("$0.00");
  });
  it("handles negatives and missing cents", () => {
    expect(formatMoney("-20")).toBe("-$20.00");
    expect(formatMoney("-1234.5")).toBe("-$1,234.50");
    expect(formatMoney("12.")).toBe("$12.00");
  });
  it("is exact beyond float precision", () => {
    expect(formatMoney("9007199254740993.10")).toBe("$9,007,199,254,740,993.10");
  });
  it("rounds nothing: extra decimals are truncated half-up on string digits", () => {
    expect(formatMoney("1.005")).toBe("$1.01");
    expect(formatMoney("1.994")).toBe("$1.99");
    expect(formatMoney("999.999")).toBe("$1,000.00");
  });
  it("throws on non-numeric input", () => {
    for (const bad of ["", "abc", "1e5", "1,000", "NaN", "--1", " 1", "1.2.3"]) {
      expect(() => formatMoney(bad)).toThrow();
    }
  });
});

describe("safeMoney", () => {
  it("formats good input and shows a dash for bad input", () => {
    expect(safeMoney("4021.96")).toBe("$4,021.96");
    expect(safeMoney("abc")).toBe("—");
    expect(safeMoney("")).toBe("—");
    expect(safeMoney(undefined as unknown as string)).toBe("—");
    expect(safeMoney(null as unknown as string)).toBe("—");
  });
});

describe("stateLabel", () => {
  it("humanises states", () => {
    expect(stateLabel("not_an_exception")).toBe("Not an exception");
    expect(stateLabel("referral_approved")).toBe("Referral approved");
    expect(stateLabel("flagged")).toBe("Flagged");
  });
});

describe("shortIds", () => {
  const a = "cdbb69" + "0".repeat(58);
  it("uses AUD- plus the first 6 uppercase hex chars", () => {
    expect(shortIds([a]).get(a)).toBe("AUD-CDBB69");
  });
  it("lengthens colliding ids to 8 chars and leaves others at 6", () => {
    const b = "cdbb69" + "12" + "0".repeat(56);
    const c = "cdbb69" + "ab" + "0".repeat(56);
    const other = "ffee01" + "0".repeat(58);
    const m = shortIds([b, c, other]);
    expect(m.get(b)).toBe("AUD-CDBB6912");
    expect(m.get(c)).toBe("AUD-CDBB69AB");
    expect(m.get(other)).toBe("AUD-FFEE01");
  });
  it("does not treat a repeated identical id as a collision", () => {
    expect(shortIds([a, a]).get(a)).toBe("AUD-CDBB69");
  });
});

describe("timeAgo", () => {
  const now = new Date("2026-12-24T12:00:00Z");
  it("formats relative times", () => {
    expect(timeAgo("2026-12-24T10:00:00Z", now)).toBe("2h ago");
    expect(timeAgo("2026-12-24T11:55:00Z", now)).toBe("5m ago");
    expect(timeAgo("2026-12-24T11:59:50Z", now)).toBe("just now");
    expect(timeAgo("2026-12-21T12:00:00Z", now)).toBe("3d ago");
  });
  it("shows a dash for an unparseable timestamp", () => {
    expect(timeAgo("not a date", now)).toBe("—");
  });
});
