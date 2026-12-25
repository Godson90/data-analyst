import { beforeEach, describe, expect, it } from "vitest";
import type { CaseSummary } from "./api";
import { shortIds } from "./format";
import { DEFAULT_VIEW, SavedViews, applyFilter, paginate, parseParams, sortCases, toParams } from "./queue";

function mk(id: string, over: Partial<CaseSummary> = {}): CaseSummary {
  return {
    case_id: id,
    rule_id: "R1",
    rule_version: "1",
    domain: "d",
    entity_key: "V-1",
    evidence_ids: [],
    amount_at_risk: "50.00",
    score: 0.5,
    reason: "",
    state: "open",
    assignees: ["auditor-1"],
    confirmed_by: null,
    referred_by: null,
    vendor_name: null,
    ...over,
  };
}

const ID_A = "cdbb69" + "0".repeat(58);
const ID_B = "aa0011" + "1".repeat(58);

describe("applyFilter", () => {
  const cases = [mk(ID_A, { entity_key: "ACME-9" }), mk(ID_B, { rule_id: "DUP", amount_at_risk: "99.99" })];
  const ids = shortIds(cases.map((c) => c.case_id));
  it("matches the short id case-insensitively", () => {
    expect(applyFilter(cases, { q: "AUD-CDBB69" }, ids).map((c) => c.case_id)).toEqual([ID_A]);
    expect(applyFilter(cases, { q: "aud-cdbb69" }, ids).map((c) => c.case_id)).toEqual([ID_A]);
  });
  it("matches id prefix, vendor and rule", () => {
    expect(applyFilter(cases, { q: "aa00" }, ids)).toHaveLength(1);
    expect(applyFilter(cases, { q: "acme" }, ids)).toHaveLength(1);
    expect(applyFilter(cases, { q: "dup" }, ids)).toHaveLength(1);
  });
  it("compares minAmount in cents", () => {
    expect(applyFilter(cases, { minAmount: "100.00" }, ids)).toHaveLength(0);
    expect(applyFilter(cases, { minAmount: "99.99" }, ids).map((c) => c.case_id)).toEqual([ID_B]);
  });
  it("filters by score, state, rule, assignee", () => {
    expect(applyFilter(cases, { minScore: 0.9 }, ids)).toHaveLength(0);
    expect(applyFilter(cases, { states: ["confirmed"] }, ids)).toHaveLength(0);
    expect(applyFilter(cases, { rules: ["DUP"] }, ids)).toHaveLength(1);
    expect(applyFilter(cases, { assignee: "nobody" }, ids)).toHaveLength(0);
  });
});

describe("sortCases", () => {
  it("sorts amounts as cents, not text", () => {
    const cs = [mk("a", { amount_at_risk: "9.99" }), mk("b", { amount_at_risk: "10.00" })];
    expect(sortCases(cs, "amount", "desc").map((c) => c.case_id)).toEqual(["b", "a"]);
    expect(sortCases(cs, "amount", "asc").map((c) => c.case_id)).toEqual(["a", "b"]);
  });
  it("is stable for ties in both directions", () => {
    const cs = [mk("a"), mk("b"), mk("c")];
    expect(sortCases(cs, "score", "asc").map((c) => c.case_id)).toEqual(["a", "b", "c"]);
    expect(sortCases(cs, "score", "desc").map((c) => c.case_id)).toEqual(["a", "b", "c"]);
  });
});

describe("paginate", () => {
  it("gives 50/50/20 for 120 items", () => {
    const items = Array.from({ length: 120 }, (_, i) => i);
    expect([1, 2, 3].map((p) => paginate(items, p).length)).toEqual([50, 50, 20]);
  });
});

describe("SavedViews", () => {
  beforeEach(() => {
    const store = new Map<string, string>();
    (globalThis as { localStorage?: unknown }).localStorage = {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => void store.set(k, v),
      removeItem: (k: string) => void store.delete(k),
    };
  });
  it("includes the default view", () => {
    expect(SavedViews.load()[0]).toEqual(DEFAULT_VIEW);
    expect(DEFAULT_VIEW.filter).toEqual({ minScore: 0.9, states: ["open", "needs_follow_up"] });
  });
  it("round-trips save and remove", () => {
    SavedViews.save("Mine", { q: "acme" });
    expect(SavedViews.load().map((v) => v.name)).toEqual([DEFAULT_VIEW.name, "Mine"]);
    expect(SavedViews.load()[1].filter).toEqual({ q: "acme" });
    SavedViews.remove("Mine");
    expect(SavedViews.load()).toHaveLength(1);
  });
});

describe("url params", () => {
  it("round-trips table state and keeps unrelated params", () => {
    const t = { filter: { q: "x", states: ["open"], minScore: 0.9 }, sort: "amount" as const, dir: "asc" as const, page: 2 };
    const sp = toParams(t, new URLSearchParams("tab=approved"));
    expect(sp.get("tab")).toBe("approved");
    expect(parseParams(sp)).toEqual(t);
  });
});
