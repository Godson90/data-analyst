import { describe, expect, it } from "vitest";
import type { CaseSummary } from "./api";
import {
  attention,
  cellKey,
  centsToString,
  confirmRateLabel,
  donutData,
  flaggedCases,
  greeting,
  heatmapGrid,
  ruleExposure,
  vendorExposure,
} from "./charts";

const mk = (over: Partial<CaseSummary>): CaseSummary => ({
  case_id: "c",
  rule_id: "DUP",
  rule_version: "1",
  domain: "d",
  entity_key: "V1",
  evidence_ids: [],
  amount_at_risk: "1.00",
  score: 0.5,
  reason: "",
  state: "open",
  assignees: [],
  confirmed_by: null,
  referred_by: null,
  vendor_name: null,
  ...over,
});

describe("donutData", () => {
  it("returns the fixed state order with labels, zero-filling gaps", () => {
    const d = donutData({ confirmed: 5, open: 14, not_an_exception: 2 });
    expect(d.map((x) => x.state)).toEqual([
      "open",
      "needs_follow_up",
      "confirmed",
      "referral_pending_second",
      "referral_approved",
      "not_an_exception",
    ]);
    expect(d.map((x) => x.count)).toEqual([14, 0, 5, 0, 0, 2]);
    expect(d[1].label).toBe("Follow-up");
    expect(d[3].label).toBe("Awaiting second sign-off");
  });
});

describe("heatmapGrid", () => {
  it("levels amounts by rank from decimal strings, with empty cells absent", () => {
    const g = heatmapGrid([
      { agency: "DOT", rule_id: "DUP", count: 1, amount: "0.20" },
      { agency: "DOT", rule_id: "SPLIT", count: 1, amount: "0.10" },
      { agency: "DHS", rule_id: "SPLIT", count: 1, amount: "0.30" },
    ]);
    expect(g.agencies).toEqual(["DHS", "DOT"]);
    expect(g.rules).toEqual(["DUP", "SPLIT"]);
    expect(g.cells[cellKey("DOT", "SPLIT")].level).toBe(1);
    expect(g.cells[cellKey("DOT", "DUP")].level).toBe(2);
    expect(g.cells[cellKey("DHS", "SPLIT")].level).toBe(3);
    expect(g.cells[cellKey("DHS", "DUP")]).toBeUndefined();
  });

  it("spreads many cells over levels 1 to 4", () => {
    const rows = Array.from({ length: 8 }, (_, i) => ({
      agency: `A${i}`,
      rule_id: "R",
      count: 1,
      amount: `${i + 1}.00`,
    }));
    const g = heatmapGrid(rows);
    expect(rows.map((r) => g.cells[cellKey(r.agency, "R")].level)).toEqual([1, 1, 2, 2, 3, 3, 4, 4]);
  });

  it("treats a zero amount as level 0", () => {
    const g = heatmapGrid([{ agency: "A", rule_id: "R", count: 0, amount: "0.00" }]);
    expect(g.cells[cellKey("A", "R")].level).toBe(0);
  });
});

describe("confirmRateLabel", () => {
  it("formats a rate and shows a dash for null", () => {
    expect(confirmRateLabel(0.6154)).toBe("62%");
    expect(confirmRateLabel(null)).toBe("—");
  });
});

describe("attention", () => {
  it("keeps open and follow-up cases, by score then exact amount", () => {
    const out = attention([
      mk({ case_id: "a", score: 0.8, amount_at_risk: "9.99" }),
      mk({ case_id: "b", score: 0.8, amount_at_risk: "10.00" }),
      mk({ case_id: "c", score: 0.95, amount_at_risk: "1.00", state: "needs_follow_up" }),
      mk({ case_id: "d", score: 0.99, state: "confirmed" }),
    ]);
    expect(out.map((c) => c.case_id)).toEqual(["c", "b", "a"]);
  });

  it("honours the limit", () => {
    const cs = Array.from({ length: 9 }, (_, i) => mk({ case_id: String(i), score: i / 10 }));
    expect(attention(cs)).toHaveLength(5);
    expect(attention(cs, 2)).toHaveLength(2);
  });
});

describe("greeting", () => {
  it("switches at 12:00 and 17:00", () => {
    expect(greeting(new Date(2026, 0, 1, 11, 59))).toBe("Good morning");
    expect(greeting(new Date(2026, 0, 1, 12, 0))).toBe("Good afternoon");
    expect(greeting(new Date(2026, 0, 1, 16, 59))).toBe("Good afternoon");
    expect(greeting(new Date(2026, 0, 1, 17, 0))).toBe("Good evening");
  });
});

describe("case-derived analytics", () => {
  const cases = [
    mk({ case_id: "1", entity_key: "V1", amount_at_risk: "0.10" }),
    mk({ case_id: "2", entity_key: "V2", amount_at_risk: "0.20", rule_id: "SPLIT" }),
    mk({ case_id: "3", entity_key: "V2", amount_at_risk: "5.00", state: "not_an_exception" }),
  ];
  it("excludes dismissed cases and applies rule and vendor filters", () => {
    expect(flaggedCases(cases, {}).map((c) => c.case_id)).toEqual(["1", "2"]);
    expect(flaggedCases(cases, { rule: "SPLIT" }).map((c) => c.case_id)).toEqual(["2"]);
    expect(flaggedCases(cases, { vendor: "V1" }).map((c) => c.case_id)).toEqual(["1"]);
  });
  it("sums exactly in cents", () => {
    const flagged = flaggedCases(cases, {});
    const v = vendorExposure(flagged, new Map([["V2", "Acme"]]));
    expect(v.map((x) => [x.vendor_id, x.name, x.amount])).toEqual([
      ["V2", "Acme", "0.20"],
      ["V1", null, "0.10"],
    ]);
    expect(ruleExposure(flagged)[0]).toMatchObject({ rule_id: "SPLIT", amount: "0.20" });
    expect(centsToString(1005n)).toBe("10.05");
  });
});
