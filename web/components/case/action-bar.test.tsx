import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { CaseDetail, Me, UserInfo } from "@/lib/api";
import { ActionBar, REFERRAL_BLOCKED } from "./action-bar";

afterEach(cleanup);

const ID = "a".repeat(64);

function makeCase(over: Partial<CaseDetail> = {}): CaseDetail {
  return {
    case_id: ID,
    rule_id: "DUP_PAY",
    rule_version: "1.0.0",
    domain: "ap",
    entity_key: "V00156",
    evidence_ids: [],
    amount_at_risk: "8043.92",
    score: 0.95,
    reason: "3 payments share an invoice number",
    state: "open",
    assignees: ["auditor-1"],
    confirmed_by: null,
    referred_by: null,
    vendor_name: null,
    history: [],
    notes: [],
    ...over,
  };
}

const auditor1: Me = { user_id: "auditor-1", display_name: "Dana Reyes", roles: ["auditor"] };
const auditor2: Me = { user_id: "auditor-2", display_name: "Sam Okafor", roles: ["auditor"] };
const sup1: Me = { user_id: "supervisor-1", display_name: "Lee Park", roles: ["supervisor"] };
const sup2: Me = { user_id: "supervisor-2", display_name: "Ana Ruiz", roles: ["supervisor"] };
const oversight: Me = { user_id: "oversight-1", display_name: "Kim Watts", roles: ["oversight"] };
const users: UserInfo[] = [
  { ...auditor1 },
  { ...auditor2 },
  { ...sup1 },
];

const button = (name: RegExp) => screen.queryByRole("button", { name });

describe("<ActionBar>", () => {
  it("shows Confirm, Not an exception and Follow-up on an open case", () => {
    render(<ActionBar case={makeCase()} me={auditor1} users={users} onAction={vi.fn()} />);
    expect(button(/^Confirm/)).toBeTruthy();
    expect(button(/^Not an exception/)).toBeTruthy();
    expect(button(/^Follow-up/)).toBeTruthy();
  });

  it("offers only confirm and dismiss on a needs_follow_up case", () => {
    render(<ActionBar case={makeCase({ state: "needs_follow_up" })} me={auditor1} users={users} onAction={vi.fn()} />);
    expect(button(/^Confirm/)).toBeTruthy();
    expect(button(/^Not an exception/)).toBeTruthy();
    expect(button(/^Follow-up/)).toBeNull();
  });

  it("disables Approve referral for the supervisor who confirmed, with the exact explanation", () => {
    const c = makeCase({ state: "confirmed", confirmed_by: "supervisor-1" });
    render(<ActionBar case={c} me={sup1} users={users} onAction={vi.fn()} />);
    const approve = button(/^Approve referral/) as HTMLButtonElement;
    expect(approve).toBeTruthy();
    expect(approve.disabled).toBe(true);
    const describedBy = approve.getAttribute("aria-describedby");
    expect(describedBy).toBeTruthy();
    expect(document.getElementById(describedBy!)?.textContent).toBe(
      "You confirmed this case; another supervisor must approve the referral",
    );
    expect(REFERRAL_BLOCKED).toBe("You confirmed this case; another supervisor must approve the referral");
  });

  it("enables Approve referral for a different supervisor", async () => {
    const onAction = vi.fn();
    const c = makeCase({ state: "confirmed", confirmed_by: "supervisor-1" });
    render(<ActionBar case={c} me={sup2} users={users} onAction={onAction} />);
    const approve = button(/^Approve referral/) as HTMLButtonElement;
    expect(approve.disabled).toBe(false);
    await userEvent.click(approve);
    expect(onAction).not.toHaveBeenCalled(); // a reason is required first
    const dialog = screen.getByRole("dialog");
    const submit = within(dialog).getByRole("button", { name: "Approve referral" }) as HTMLButtonElement;
    expect(submit.disabled).toBe(true);
    await userEvent.type(within(dialog).getByRole("textbox"), "Reviewed workpapers");
    await userEvent.click(submit);
    expect(onAction).toHaveBeenCalledWith(
      expect.objectContaining({ kind: "referral", reason: "Reviewed workpapers" }),
    );
  });

  it("shows no action buttons to oversight", () => {
    render(<ActionBar case={makeCase()} me={oversight} users={users} onAction={vi.fn()} />);
    expect(screen.queryAllByRole("button")).toHaveLength(0);
  });

  it("shows no action buttons to an auditor not assigned to the case", () => {
    render(<ActionBar case={makeCase()} me={auditor2} users={users} onAction={vi.fn()} />);
    expect(screen.queryAllByRole("button")).toHaveLength(0);
  });

  it("shows Reassign to supervisors only", () => {
    render(<ActionBar case={makeCase()} me={sup1} users={users} onAction={vi.fn()} />);
    expect(button(/^Reassign/)).toBeTruthy();
    cleanup();
    render(<ActionBar case={makeCase()} me={auditor1} users={users} onAction={vi.fn()} />);
    expect(button(/^Reassign/)).toBeNull();
  });

  it("C confirms, F marks for follow-up, and keys do nothing when the button is hidden", () => {
    const onAction = vi.fn();
    render(<ActionBar case={makeCase({ state: "needs_follow_up" })} me={auditor1} users={users} onAction={onAction} />);
    fireEvent.keyDown(document.body, { key: "f" });
    expect(onAction).not.toHaveBeenCalled();
    fireEvent.keyDown(document.body, { key: "c" });
    expect(onAction).toHaveBeenCalledWith(expect.objectContaining({ kind: "disposition", state: "confirmed" }));
  });

  it("keeps the dismiss submit disabled while the reason is only spaces", async () => {
    const onAction = vi.fn();
    render(<ActionBar case={makeCase()} me={auditor1} users={users} onAction={onAction} />);
    await userEvent.click(button(/^Not an exception/)!);
    const dialog = await screen.findByRole("dialog");
    const reason = within(dialog).getByRole("textbox");
    await userEvent.type(reason, "   ");
    const submit = within(dialog).getByRole("button", { name: "Mark not an exception" }) as HTMLButtonElement;
    expect(submit.disabled).toBe(true);
    expect(within(dialog).getByText("A reason is required to mark a case as not an exception")).toBeTruthy();
    await userEvent.type(reason, "Vendor credit memo on file");
    expect(submit.disabled).toBe(false);
    await userEvent.click(submit);
    expect(onAction).toHaveBeenCalledWith(
      expect.objectContaining({ kind: "disposition", state: "not_an_exception", reason: "Vendor credit memo on file" }),
    );
  });

  it("does not confirm when C is typed inside the dismiss reason", async () => {
    const onAction = vi.fn();
    render(<ActionBar case={makeCase()} me={auditor1} users={users} onAction={onAction} />);
    fireEvent.keyDown(document.body, { key: "d" });
    const dialog = await screen.findByRole("dialog");
    const reason = within(dialog).getByRole("textbox");
    await userEvent.type(reason, "c");
    expect((reason as HTMLTextAreaElement).value).toBe("c");
    expect(onAction).not.toHaveBeenCalled();
  });

  it("ignores C, D and F while another dialog (such as the ? help) has focus", () => {
    const onAction = vi.fn();
    render(<ActionBar case={makeCase()} me={auditor1} users={users} onAction={onAction} />);
    const help = document.createElement("div");
    help.setAttribute("role", "dialog");
    const inner = document.createElement("button");
    help.appendChild(inner);
    document.body.appendChild(help);
    for (const key of ["c", "f", "d"]) fireEvent.keyDown(inner, { key });
    expect(onAction).not.toHaveBeenCalled();
    expect(screen.queryByRole("dialog", { name: /not an exception/i })).toBeNull();
    help.remove();
    fireEvent.keyDown(document.body, { key: "c" });
    expect(onAction).toHaveBeenCalledTimes(1);
  });
});
