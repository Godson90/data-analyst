import { describe, expect, it, vi } from "vitest";
import { fetchCase, fetchCases, formatMoney, stateLabel, ApiError } from "./cases";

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

describe("stateLabel", () => {
  it("humanises states", () => {
    expect(stateLabel("not_an_exception")).toBe("Not an exception");
    expect(stateLabel("referral_approved")).toBe("Referral approved");
    expect(stateLabel("flagged")).toBe("Flagged");
  });
});

const row = { case_id: "c1", rule_id: "r", entity_key: "e", amount_at_risk: "1.00", score: 0.5, state: "flagged", reason: "x" };

describe("fetchCases", () => {
  it("sends bearer header, no-store, and returns JSON", async () => {
    const f = vi.fn().mockResolvedValue({ ok: true, status: 200, json: async () => [row] });
    vi.stubGlobal("fetch", f);
    const out = await fetchCases("http://api/", "tok");
    expect(out).toEqual([row]);
    const [url, init] = f.mock.calls[0];
    expect(url).toBe("http://api/cases");
    expect(init.headers.Authorization).toBe("Bearer tok");
    expect(init.cache).toBe("no-store");
  });
  it("throws ApiError carrying status on non-2xx", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: false, status: 401, json: async () => ({}) }));
    await expect(fetchCases("http://api", "t")).rejects.toMatchObject({ status: 401 });
    await expect(fetchCases("http://api", "t")).rejects.toBeInstanceOf(ApiError);
  });
});

describe("fetchCase", () => {
  const id = "ab".repeat(32);
  it("requests the case path for a valid id", async () => {
    const f = vi.fn().mockResolvedValue({ ok: true, status: 200, json: async () => ({ ...row, history: [] }) });
    vi.stubGlobal("fetch", f);
    await fetchCase("http://api", "tok", id);
    expect(f.mock.calls[0][0]).toBe(`http://api/cases/${id}`);
  });
  it.each(["..", "abc", "a/b", "AB".repeat(32)])("rejects %s with ApiError 404 and no request", async (bad) => {
    const f = vi.fn();
    vi.stubGlobal("fetch", f);
    await expect(fetchCase("http://api", "tok", bad)).rejects.toMatchObject({ status: 404 });
    await expect(fetchCase("http://api", "tok", bad)).rejects.toBeInstanceOf(ApiError);
    expect(f).not.toHaveBeenCalled();
  });
});
