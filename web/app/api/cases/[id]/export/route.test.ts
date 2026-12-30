import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({ fetchExport: vi.fn() }));
vi.mock("@/lib/api", async () => {
  const { ApiError } = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return { ...api, ApiError };
});

import { ApiError } from "@/lib/api";
import { GET } from "./route";

const ID = "a".repeat(64);
const call = (query = "") =>
  GET(new Request(`http://x/api/cases/${ID}/export${query}`), { params: Promise.resolve({ id: ID }) });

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
    expect(api.fetchExport).toHaveBeenCalledWith(ID, "zip");
  });

  it("streams the workpaper PDF with ?format=pdf", async () => {
    api.fetchExport.mockResolvedValue(
      new Response("%PDF", { headers: { "Content-Disposition": 'attachment; filename="case-aaaaaaaaaaaa-20261229T101500Z.pdf"' } }),
    );
    const res = await call("?format=pdf");
    expect(res.headers.get("Content-Type")).toBe("application/pdf");
    expect(res.headers.get("Content-Disposition")).toBe('attachment; filename="case-aaaaaaaaaaaa-20261229T101500Z.pdf"');
    expect(api.fetchExport).toHaveBeenCalledWith(ID, "pdf");
  });

  it("does not pass a zip filename off as the PDF, and refuses other formats without calling the API", async () => {
    api.fetchExport.mockResolvedValue(
      new Response("%PDF", { headers: { "Content-Disposition": 'attachment; filename="case-aaaaaaaaaaaa-20261229T101500Z.zip"' } }),
    );
    expect((await call("?format=pdf")).headers.get("Content-Disposition")).toBe('attachment; filename="case-export.pdf"');
    api.fetchExport.mockClear();
    const res = await call("?format=docx");
    expect(res.status).toBe(422);
    expect(api.fetchExport).not.toHaveBeenCalled();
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
