import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { CaseDetail, Me, UserInfo } from "@/lib/api";
vi.mock("sonner", () => ({ toast: { error: vi.fn(), success: vi.fn() } }));

import { toast } from "sonner";
import {
  ActionBar,
  AWAITING_SECOND,
  CONFIRM_REQUIRED,
  FOLLOW_UP_REQUIRED,
  REFERRAL_BLOCKED,
  REFERRAL_FIRST_SIGNED,
  REFERRAL_NOTES_OPEN,
  REFERRAL_VERIFIED,
} from "./action-bar";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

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
  it("Confirm asks for the auditor's own reason before acting", async () => {
    const onAction = vi.fn();
    render(<ActionBar case={makeCase()} me={auditor1} users={users} onAction={onAction} />);
    await userEvent.click(button(/^Confirm/)!);
    expect(onAction).not.toHaveBeenCalled();
    const dialog = screen.getByRole("dialog", { name: "Confirm potential exception" });
    expect(within(dialog).getByText(CONFIRM_REQUIRED)).toBeTruthy();
    const submit = within(dialog).getByRole("button", { name: "Confirm potential exception" });
    expect((submit as HTMLButtonElement).disabled).toBe(true);
    await userEvent.type(within(dialog).getByRole("textbox"), "  Two payments share invoice 4471; vendor confirmed one copy  ");
    await userEvent.click(submit);
    expect(onAction).toHaveBeenCalledWith(
      expect.objectContaining({
        kind: "disposition",
        state: "confirmed",
        reason: "Two payments share invoice 4471; vendor confirmed one copy",
        label: "Confirmed",
      }),
    );
  });

  it("Follow-up asks for the auditor's own reason before acting", async () => {
    const onAction = vi.fn();
    render(<ActionBar case={makeCase()} me={auditor1} users={users} onAction={onAction} />);
    await userEvent.click(button(/^Follow-up/)!);
    const dialog = screen.getByRole("dialog", { name: "Mark for follow-up" });
    expect(within(dialog).getByText(FOLLOW_UP_REQUIRED)).toBeTruthy();
    await userEvent.type(within(dialog).getByRole("textbox"), "Awaiting remittance copy from vendor");
    await userEvent.click(within(dialog).getByRole("button", { name: "Mark for follow-up" }));
    expect(onAction).toHaveBeenCalledWith(
      expect.objectContaining({ state: "needs_follow_up", reason: "Awaiting remittance copy from vendor" }),
    );
  });

  it("the C and F shortcuts open the reason box and send nothing yet", async () => {
    const onAction = vi.fn();
    render(<ActionBar case={makeCase()} me={auditor1} users={users} onAction={onAction} />);
    fireEvent.keyDown(window, { key: "c" });
    expect(await screen.findByRole("dialog", { name: "Confirm potential exception" })).toBeTruthy();
    expect(onAction).not.toHaveBeenCalled();
    expect((screen.getByRole("textbox") as HTMLTextAreaElement).value).toBe("");
  });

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
      expect.objectContaining({ kind: "referral", reason: "Reviewed workpapers", label: "Referral approved (first sign-off)" }),
    );
  });

  const blockedText = (name: RegExp) => {
    const approve = button(name) as HTMLButtonElement;
    expect(approve.disabled).toBe(true);
    return document.getElementById(approve.getAttribute("aria-describedby")!)?.textContent;
  };

  it("shows Awaiting second sign-off and lets a different supervisor give it", async () => {
    const onAction = vi.fn();
    const c = makeCase({
      state: "referral_pending_second",
      confirmed_by: "auditor-1",
      referral_approvals: [{ approver: "supervisor-1", created_at: "2026-12-28T10:00:00Z" }],
    });
    render(<ActionBar case={c} me={sup2} users={users} onAction={onAction} />);
    expect(screen.getByText(AWAITING_SECOND)).toBeTruthy();
    expect(AWAITING_SECOND).toBe("Awaiting second sign-off");
    const approve = button(/^Approve referral/) as HTMLButtonElement;
    expect(approve.disabled).toBe(false);
    await userEvent.click(approve);
    const dialog = screen.getByRole("dialog");
    await userEvent.type(within(dialog).getByRole("textbox"), "Second review done");
    await userEvent.click(within(dialog).getByRole("button", { name: "Approve referral" }));
    expect(onAction).toHaveBeenCalledWith(
      expect.objectContaining({ kind: "referral", reason: "Second review done", label: "Referral approved" }),
    );
  });

  it("blocks the supervisor who gave the first sign-off from giving the second", () => {
    const c = makeCase({
      state: "referral_pending_second",
      confirmed_by: "auditor-1",
      referral_approvals: [{ approver: "supervisor-1", created_at: "2026-12-28T10:00:00Z" }],
    });
    render(<ActionBar case={c} me={sup1} users={users} onAction={vi.fn()} />);
    expect(screen.getByText(AWAITING_SECOND)).toBeTruthy();
    expect(blockedText(/^Approve referral/)).toBe(REFERRAL_FIRST_SIGNED);
  });

  it("blocks a supervisor who verified a claim on the case", () => {
    const c = makeCase({ state: "confirmed", confirmed_by: "auditor-1" });
    render(<ActionBar case={c} me={sup2} users={users} verifiers={["supervisor-2"]} onAction={vi.fn()} />);
    expect(blockedText(/^Approve referral/)).toBe(REFERRAL_VERIFIED);
  });

  it("blocks the referral while a review note is open", () => {
    const c = makeCase({
      state: "confirmed",
      confirmed_by: "auditor-1",
      review_notes: [
        { id: 1, run_id: null, author: "supervisor-1", body: "Check", created_at: "x", resolution: null, resolved_by: null, resolved_at: null },
      ],
    });
    render(<ActionBar case={c} me={sup2} users={users} onAction={vi.fn()} />);
    expect(blockedText(/^Approve referral/)).toBe(REFERRAL_NOTES_OPEN);
  });

  it("offers the workpaper PDF and the evidence bundle when there is a dossier, through the same-origin route", async () => {
    const f = vi.fn(async () => new Response(JSON.stringify({ detail: "No dossier for this case" }), { status: 404 }));
    vi.stubGlobal("fetch", f);
    render(<ActionBar case={makeCase()} me={auditor1} users={users} hasDossier onAction={vi.fn()} />);
    await userEvent.click(button(/^Export workpaper \(PDF\)/)!);
    expect(f).toHaveBeenCalledWith(`/api/cases/${ID}/export?format=pdf`, expect.anything());
    expect(toast.error).toHaveBeenCalledWith("No dossier for this case");
    await userEvent.click(button(/^Evidence bundle/)!);
    expect(f).toHaveBeenLastCalledWith(`/api/cases/${ID}/export`, expect.anything());
    cleanup();
    render(<ActionBar case={makeCase()} me={auditor1} users={users} onAction={vi.fn()} />);
    expect(button(/^Export workpaper/)).toBeNull();
    expect(button(/^Evidence bundle/)).toBeNull();
  });

  it("saves the PDF under the route's filename", async () => {
    const res = new Response(new Blob(["%PDF-1.4"], { type: "application/pdf" }), {
      headers: { "Content-Disposition": 'attachment; filename="case-aaaaaaaaaaaa-20261229T101500Z.pdf"' },
    });
    vi.stubGlobal("fetch", vi.fn(async () => res));
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:x"), revokeObjectURL: vi.fn() }));
    const clicked: string[] = [];
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
      clicked.push(this.download);
    });
    render(<ActionBar case={makeCase()} me={auditor1} users={users} hasDossier onAction={vi.fn()} />);
    await userEvent.click(button(/^Export workpaper \(PDF\)/)!);
    await vi.waitFor(() => expect(clicked).toEqual(["case-aaaaaaaaaaaa-20261229T101500Z.pdf"]));
    click.mockRestore();
  });

  it("saves the evidence bundle zip under the route's filename", async () => {
    const blob = new Blob(["PK"], { type: "application/zip" });
    const res = new Response(blob, { headers: { "Content-Disposition": 'attachment; filename="case-aaaaaaaaaaaa-20261229T101500Z.zip"' } });
    vi.stubGlobal("fetch", vi.fn(async () => res));
    const createObjectURL = vi.fn(() => "blob:x");
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL, revokeObjectURL: vi.fn() }));
    const clicked: string[] = [];
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
      clicked.push(this.download);
    });
    render(<ActionBar case={makeCase()} me={auditor1} users={users} hasDossier onAction={vi.fn()} />);
    await userEvent.click(button(/^Evidence bundle/)!);
    await vi.waitFor(() => expect(clicked).toEqual(["case-aaaaaaaaaaaa-20261229T101500Z.zip"]));
    click.mockRestore();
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

  it("C opens the confirm reason box, and F does nothing when Follow-up is hidden", async () => {
    const onAction = vi.fn();
    render(<ActionBar case={makeCase({ state: "needs_follow_up" })} me={auditor1} users={users} onAction={onAction} />);
    fireEvent.keyDown(document.body, { key: "f" });
    expect(onAction).not.toHaveBeenCalled();
    fireEvent.keyDown(document.body, { key: "c" });
    expect(await screen.findByRole("dialog", { name: "Confirm potential exception" })).toBeTruthy();
    expect(onAction).not.toHaveBeenCalled(); // the reason comes first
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

  it("ignores C, D and F while another dialog (such as the ? help) has focus", async () => {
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
    expect(screen.queryByRole("dialog", { name: /confirm potential exception/i })).toBeNull();
    help.remove();
    fireEvent.keyDown(document.body, { key: "c" });
    expect(await screen.findByRole("dialog", { name: "Confirm potential exception" })).toBeTruthy();
  });
});
