import { readFileSync } from "node:fs";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  ApiError,
  fetchExport,
  getAudit,
  getCase,
  getEvidence,
  getNotes,
  getWorkpaper,
  listCases,
  postDisposition,
  postIndependence,
  postResolution,
  postReviewNote,
  postVerification,
  postWorkpaper,
} from "./api";

vi.mock("./session", () => ({
  getSession: async () => ({ apiBase: "http://api/", token: "tok", devUser: null }),
}));

afterEach(() => vi.unstubAllGlobals());

const ok = (body: unknown) => ({ ok: true, status: 200, json: async () => body });
const id = "ab".repeat(32);

describe("api client", () => {
  it("sends the bearer header, no-store, and returns JSON", async () => {
    const f = vi.fn().mockResolvedValue(ok([]));
    vi.stubGlobal("fetch", f);
    expect(await listCases()).toEqual([]);
    const [url, init] = f.mock.calls[0];
    expect(url).toBe("http://api/cases");
    expect(init.headers.Authorization).toBe("Bearer tok");
    expect(init.cache).toBe("no-store");
  });

  it("turns a 409 with a detail body into ApiError(409, detail)", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({ ok: false, status: 409, json: async () => ({ detail: "X" }) }),
    );
    const err = await postDisposition(id, "confirmed", "r").catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err).toMatchObject({ status: 409, detail: "X" });
  });

  it("tolerates an error body that is not JSON or has no string detail", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({ ok: false, status: 502, json: async () => { throw new Error("x"); } }),
    );
    await expect(listCases()).rejects.toMatchObject({ status: 502, detail: undefined });
  });

  it("posts JSON for mutations", async () => {
    const f = vi.fn().mockResolvedValue(ok({}));
    vi.stubGlobal("fetch", f);
    await postDisposition(id, "confirmed", "because");
    const [url, init] = f.mock.calls[0];
    expect(url).toBe(`http://api/cases/${id}/disposition`);
    expect(init.method).toBe("POST");
    expect(init.headers["Content-Type"]).toBe("application/json");
    expect(JSON.parse(init.body)).toEqual({ state: "confirmed", reason: "because" });
  });

  it.each(["..", "abc", "a/b", "AB".repeat(32)])("rejects bad id %s with 404 and no request", async (bad) => {
    const f = vi.fn();
    vi.stubGlobal("fetch", f);
    for (const call of [getCase, getEvidence, getNotes]) {
      await expect(call(bad)).rejects.toMatchObject({ status: 404 });
    }
    await expect(postDisposition(bad, "confirmed", "")).rejects.toMatchObject({ status: 404 });
    expect(f).not.toHaveBeenCalled();
  });

  it("is server-only", () => {
    const src = readFileSync(new URL("./api.ts", import.meta.url), "utf8");
    expect(src).toMatch(/^import "server-only";/m);
  });

  it("getAudit builds kind and before query", async () => {
    const f = vi.fn().mockResolvedValue(ok({ records: [], verified: true }));
    vi.stubGlobal("fetch", f);
    await getAudit(10, "denied");
    await getAudit();
    expect(f.mock.calls[0][0]).toBe("http://api/audit?limit=50&kind=denied&before=10");
    expect(f.mock.calls[1][0]).toBe("http://api/audit?limit=50&kind=changes");
  });

  it("sends the review calls to their endpoints with the documented bodies", async () => {
    const f = vi.fn().mockResolvedValue(ok({}));
    vi.stubGlobal("fetch", f);
    await postVerification(id, "c-1", "disagree", "Amount differs");
    await postWorkpaper(id, "# Edited");
    await getWorkpaper(id);
    await postReviewNote(id, "Tie out the invoice");
    await postResolution(id, 7, "Tied out");
    await postIndependence(id, "No relationship", ["Vendor V00001"]);
    const calls = f.mock.calls.map(([url, init]) => [url, init.method, init.body && JSON.parse(init.body)]);
    expect(calls).toEqual([
      [`http://api/cases/${id}/dossier/claims/c-1/verification`, "POST", { verdict: "disagree", note: "Amount differs" }],
      [`http://api/cases/${id}/dossier/workpaper`, "POST", { body_md: "# Edited" }],
      [`http://api/cases/${id}/dossier/workpaper`, "GET", undefined],
      [`http://api/cases/${id}/review-notes`, "POST", { body: "Tie out the invoice" }],
      [`http://api/cases/${id}/review-notes/7/resolution`, "POST", { resolution: "Tied out" }],
      [`http://api/cases/${id}/independence`, "POST", { statement: "No relationship", parties_checked: ["Vendor V00001"] }],
    ]);
  });

  it("refuses a claim or note id that is not plain without a request", async () => {
    const f = vi.fn();
    vi.stubGlobal("fetch", f);
    for (const bad of ["../x", "a/b", "", "<img>", "A".repeat(65)]) {
      await expect(postVerification(id, bad, "agree", "")).rejects.toMatchObject({ status: 404 });
    }
    for (const bad of [0, -1, 1.5, Number.NaN]) {
      await expect(postResolution(id, bad, "x")).rejects.toMatchObject({ status: 404 });
    }
    expect(f).not.toHaveBeenCalled();
  });

  it("fetchExport asks for the zip with the bearer header and returns the raw response", async () => {
    const res = { ok: true, status: 200 };
    const f = vi.fn().mockResolvedValue(res);
    vi.stubGlobal("fetch", f);
    expect(await fetchExport(id)).toBe(res);
    expect(f.mock.calls[0][0]).toBe(`http://api/cases/${id}/export`);
    expect(f.mock.calls[0][1].headers).toMatchObject({ Authorization: "Bearer tok", Accept: "application/zip" });
    await expect(fetchExport("bad")).rejects.toMatchObject({ status: 404 });
  });

  it("fetchExport asks for the PDF with ?format=pdf", async () => {
    const f = vi.fn().mockResolvedValue({ ok: true, status: 200 });
    vi.stubGlobal("fetch", f);
    await fetchExport(id, "pdf");
    expect(f.mock.calls[0][0]).toBe(`http://api/cases/${id}/export?format=pdf`);
    expect(f.mock.calls[0][1].headers).toMatchObject({ Accept: "application/pdf" });
  });
});
