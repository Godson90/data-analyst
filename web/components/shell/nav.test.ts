import { describe, expect, it } from "vitest";
import { navSections } from "./app-sidebar";

const ids = (roles: string[]) => navSections(roles).flatMap((s) => s.items.map((i) => i.id));

describe("navSections", () => {
  it("shows Referrals to supervisor and oversight only", () => {
    expect(ids(["supervisor"])).toContain("referrals");
    expect(ids(["oversight"])).toContain("referrals");
    expect(ids(["auditor"])).not.toContain("referrals");
    expect(ids(["data_steward"])).not.toContain("referrals");
  });
});
