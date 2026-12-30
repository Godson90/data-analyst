import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({ fetchExport: vi.fn() }));
vi.mock("@/lib/api", async () => {
  const { ApiError } = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return { ...api, ApiError };
});

import { ApiError } from "@/lib/api";
import { GET } from "./route";

const ID = "a".repeat(64);
const call = () => GET(new Request(`http://x/api/cases/${ID}/export`), { params: Promise.resolve({ id: ID }) });

beforeEach(() => vi.clearAllMocks());

describe("GET /api/cases/[id]/export", () => {
  it("streams the zip as an attachment with the API's filename", async () => {
    api.fetchExport.mockResolvedValue(
      new Response("PK", { headers: { "Content-Disposition": 'attachment; filename="case-aaaaaaaaaaaa-20261229T101500Z.zip"' } }),
    );
    const res = await call();
    expect(res.status).toBe(200);
    expect(res.headers.get("Content-Type")).toBe("application/zip");
    expect(res.headers.get("Content-Disposition")).toBe('attachment; filename="case-aaaaaaaaaaaa-20261229T101500Z.zip"');
    expect(res.headers.get("Cache-Control")).toBe("private, no-store");
    expect(await res.text()).toBe("PK");
    expect(api.fetchExport).toHaveBeenCalledWith(ID);
  });

  it("falls back to a fixed filename when the API's is not the expected shape", async () => {
    api.fetchExport.mockResolvedValue(
      new Response("PK", { headers: { "Content-Disposition": 'attachment; filename="../evil\" onload=\"x.zip"' } }),
    );
    expect((await call()).headers.get("Content-Disposition")).toBe('attachment; filename="case-export.zip"');
  });

  it("passes on 401/403/404 with the API's detail and maps anything else to 502", async () => {
    api.fetchExport.mockRejectedValue(new ApiError(404, "No dossier for this case"));
    let res = await call();
    expect(res.status).toBe(404);
    expect(await res.json()).toEqual({ detail: "No dossier for this case" });
    api.fetchExport.mockRejectedValue(new ApiError(500, "boom"));
    res = await call();
    expect(res.status).toBe(502);
    expect(await res.json()).toEqual({ detail: "The export could not be built." });
  });
});
