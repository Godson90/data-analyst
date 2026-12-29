import { describe, expect, it } from "vitest";
import type { Citation } from "./api";
import { chipLabel, formatMoney, safeMoney, shortIds, stateLabel, timeAgo } from "./format";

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
  it("names the two-supervisor middle state", () => {
    expect(stateLabel("referral_pending_second")).toBe("Awaiting second sign-off");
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

describe("chipLabel", () => {
  const cite = (over: Record<string, unknown>) => ({ source_type: "payment", source_id: "payment:P000123", ...over }) as unknown as Citation;
  const HOSTILE = [
    "<img src=x onerror=alert(1)>",
    "javascript:alert(1)",
    '" onmouseover="x',
    "A".repeat(10_000),
    "D00001\u202Egpj.exe",
    "",
  ];

  it("reads Payment P000123 for a payment citation, not the raw source id", () => {
    expect(chipLabel(cite({}))).toBe("Payment P000123");
  });

  it("labels each known type and keeps other ids as they are", () => {
    expect(chipLabel(cite({ source_type: "vendor", source_id: "V00156" }))).toBe("Vendor V00156");
    expect(chipLabel(cite({ source_type: "document", source_id: "D00007", page: 2 }))).toBe("Document D00007 p.2");
    expect(chipLabel(cite({ source_type: "employee_match", source_id: "E0042" }))).toBe("Employee match E0042");
    expect(chipLabel(cite({ source_type: "exclusion", source_id: "V00156" }))).toBe("Exclusion V00156");
    expect(chipLabel(cite({ source_type: "finding", source_id: "f-1" }))).toBe("Finding f-1");
    expect(chipLabel(cite({ source_type: "vendor", source_id: "remit:D00001" }))).toBe("Vendor remit:D00001");
  });

  it("reads source for an unknown or hostile source type", () => {
    for (const t of [...HOSTILE, "toString", "__proto__", 7, null]) {
      expect(chipLabel(cite({ source_type: t, source_id: "V00156" }))).toBe("source V00156");
    }
  });

  it("reads invalid id for any id outside the safe pattern", () => {
    for (const id of [...HOSTILE, "A".repeat(65), "P 1", 123, null, undefined]) {
      expect(chipLabel(cite({ source_type: "vendor", source_id: id }))).toBe("Vendor invalid id");
    }
    expect(chipLabel(cite({ source_id: "A".repeat(64) }))).toBe(`Payment ${"A".repeat(64)}`);
  });

  it("adds a page only for a positive integer", () => {
    expect(chipLabel(cite({ source_type: "document", source_id: "D00007", page: 3 }))).toBe("Document D00007 p.3");
    for (const page of [0, -1, 1.5, "2", "<b>", Number.NaN, Infinity, 1e300, null]) {
      expect(chipLabel(cite({ source_type: "document", source_id: "D00007", page }))).toBe("Document D00007");
    }
  });

  it("never carries a hostile payload through to the label", () => {
    for (const bad of HOSTILE) {
      const label = chipLabel(cite({ source_type: bad, source_id: bad, page: bad, quote: bad }));
      expect(label).toBe("source invalid id");
    }
  });
});
