import { readFileSync } from "node:fs";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, getAudit, getCase, getEvidence, getNotes, listCases, postDisposition } from "./api";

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
});
