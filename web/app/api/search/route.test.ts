import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({ getMe: vi.fn(), listCases: vi.fn() }));
vi.mock("@/lib/api", async () => {
  const { ApiError } = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return { ...api, ApiError };
});

import { GET } from "./route";

const CASE = {
  case_id: "a".repeat(64),
  rule_id: "DUP_PAY",
  entity_key: "V00156",
  vendor_name: "Acme Supplies",
};

const search = async (q: string) =>
  (await (await GET(new Request(`http://x/api/search?q=${q}`))).json()) as {
    results: { type: string; label: string }[];
  };

beforeEach(() => {
  vi.clearAllMocks();
  api.listCases.mockResolvedValue([CASE]);
});

describe("GET /api/search", () => {
  it("matches the vendor id for case and vendor results", async () => {
    api.getMe.mockResolvedValue({ roles: ["auditor"] });
    const { results } = await search("v00156");
    expect(results.map((r) => r.type)).toEqual(expect.arrayContaining(["case", "vendor"]));
  });

  it("offers the Referrals page to supervisors but not auditors", async () => {
    api.getMe.mockResolvedValue({ roles: ["auditor"] });
    expect((await search("referr")).results).toEqual([]);
    api.getMe.mockResolvedValue({ roles: ["supervisor"] });
    expect((await search("referr")).results.map((r) => r.label)).toContain("Referrals");
  });
});
