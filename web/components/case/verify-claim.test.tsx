import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Verification } from "@/lib/api";

const actions = vi.hoisted(() => ({ verifyClaim: vi.fn(), recordIndependence: vi.fn() }));
vi.mock("@/app/actions", () => actions);
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

import { APPROVER_CANNOT_VERIFY, VerifyClaim } from "./verify-claim";

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

const ID = "c".repeat(64);
const names = { "auditor-1": "Dana Reyes", "supervisor-2": "Lee Chen" };
const existing: Verification[] = [
  { verifier: "supervisor-2", verdict: "disagree", note: "Invoice date differs", created_at: "2026-12-28T10:00:00Z" },
  { verifier: "auditor-1", verdict: "agree", note: "", created_at: "2026-12-27T10:00:00Z" },
];

describe("<VerifyClaim>", () => {
  it("lists existing verifications with names, verdicts and notes", () => {
    render(<VerifyClaim caseId={ID} claimId="c1" verifications={existing} names={names} canVerify={false} />);
    const list = screen.getByRole("list", { name: "Verifications" });
    const items = within(list).getAllByRole("listitem");
    expect(items[0].textContent).toContain("Lee Chen");
    expect(items[0].textContent).toContain("Disagree");
    expect(items[0].textContent).toContain("Invoice date differs");
    expect(items[1].textContent).toContain("Dana Reyes");
    expect(items[1].textContent).toContain("Agree");
    expect(screen.queryByRole("button", { name: "Agree" })).toBeNull();
  });

  it("records Agree with an empty note", async () => {
    actions.verifyClaim.mockResolvedValue({ ok: true });
    const onVerified = vi.fn();
    render(<VerifyClaim caseId={ID} claimId="c1" verifications={[]} names={names} canVerify onVerified={onVerified} />);
    await userEvent.click(screen.getByRole("button", { name: "Agree" }));
    expect(screen.getByRole("button", { name: "Agree" }).getAttribute("aria-pressed")).toBe("true");
    await userEvent.click(screen.getByRole("button", { name: "Save verification" }));
    expect(actions.verifyClaim).toHaveBeenCalledWith(ID, "c1", "agree", "");
    await waitFor(() => expect(onVerified).toHaveBeenCalled());
  });

  it("needs a note for Disagree and Could not trace", async () => {
    actions.verifyClaim.mockResolvedValue({ ok: true });
    render(<VerifyClaim caseId={ID} claimId="c1" verifications={[]} names={names} canVerify />);
    for (const verdict of ["Disagree", "Could not trace"]) {
      await userEvent.click(screen.getByRole("button", { name: verdict }));
      const save = screen.getByRole("button", { name: "Save verification" }) as HTMLButtonElement;
      expect(save.disabled).toBe(true);
    }
    await userEvent.type(screen.getByLabelText("Verification note"), "No remittance found for this payment");
    await userEvent.click(screen.getByRole("button", { name: "Save verification" }));
    expect(actions.verifyClaim).toHaveBeenCalledWith(ID, "c1", "could_not_trace", "No remittance found for this payment");
  });

  it("explains a 403 for a supervisor who approved the referral", async () => {
    actions.verifyClaim.mockResolvedValue({ ok: false, status: 403, message: "Forbidden" });
    render(<VerifyClaim caseId={ID} claimId="c1" verifications={[]} names={names} canVerify />);
    await userEvent.click(screen.getByRole("button", { name: "Agree" }));
    await userEvent.click(screen.getByRole("button", { name: "Save verification" }));
    expect((await screen.findByRole("alert")).textContent).toBe(APPROVER_CANNOT_VERIFY);
  });
});
