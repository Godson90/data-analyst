import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ReviewNote } from "@/lib/api";

const actions = vi.hoisted(() => ({ addReviewNote: vi.fn(), resolveReviewNote: vi.fn(), recordIndependence: vi.fn() }));
vi.mock("@/app/actions", () => actions);
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

import { toast } from "sonner";
import { ReviewNotes } from "./review-notes";

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

const ID = "e".repeat(64);
const names = { "supervisor-1": "Priya Nair", "auditor-1": "Dana Reyes", "supervisor-2": "Lee Chen" };
const note = (over: Partial<ReviewNote>): ReviewNote => ({
  id: 1, run_id: null, author: "supervisor-1", body: "Tie the invoice to the PO", created_at: "2026-12-28T10:00:00Z",
  resolution: null, resolved_by: null, resolved_at: null, ...over,
});
const notes = [
  note({}),
  note({ id: 2, body: "Check the bank letter", resolution: "Letter on file", resolved_by: "auditor-1", resolved_at: "2026-12-28T12:00:00Z" }),
];

describe("<ReviewNotes>", () => {
  it("lists open and resolved notes with their resolution", () => {
    render(<ReviewNotes caseId={ID} notes={notes} names={names} userId="auditor-1" canWrite={false} canResolve />);
    const items = within(screen.getByRole("list")).getAllByRole("listitem");
    expect(items[0].textContent).toContain("Tie the invoice to the PO");
    expect(items[0].textContent).toContain("Open");
    expect(items[1].textContent).toContain("Resolved by Dana Reyes");
    expect(items[1].textContent).toContain("Letter on file");
    expect(screen.getByText("1 open")).toBeTruthy();
    expect(screen.queryByLabelText("New review note")).toBeNull();
  });

  it("lets a supervisor add a review note", async () => {
    actions.addReviewNote.mockResolvedValue({ ok: true, case: {} });
    render(<ReviewNotes caseId={ID} notes={[]} names={names} userId="supervisor-1" canWrite canResolve />);
    expect(screen.getByText("No review notes.")).toBeTruthy();
    await userEvent.type(screen.getByLabelText("New review note"), "Confirm the vendor address");
    await userEvent.click(screen.getByRole("button", { name: "Add review note" }));
    expect(actions.addReviewNote).toHaveBeenCalledWith(ID, "Confirm the vendor address");
    await waitFor(() => expect((screen.getByLabelText("New review note") as HTMLTextAreaElement).value).toBe(""));
  });

  it("resolves an open note with a resolution", async () => {
    actions.resolveReviewNote.mockResolvedValue({ ok: true, case: {} });
    render(<ReviewNotes caseId={ID} notes={notes} names={names} userId="auditor-1" canWrite={false} canResolve />);
    expect(screen.getAllByRole("button", { name: "Resolve" })).toHaveLength(1); // only the open note
    await userEvent.click(screen.getByRole("button", { name: "Resolve" }));
    const save = screen.getByRole("button", { name: "Save resolution" }) as HTMLButtonElement;
    expect(save.disabled).toBe(true);
    await userEvent.type(screen.getByLabelText("Resolution"), "PO 4411 matches");
    await userEvent.click(save);
    expect(actions.resolveReviewNote).toHaveBeenCalledWith(ID, 1, "PO 4411 matches");
  });

  it("does not offer Resolve on the caller's own note or without case access", () => {
    render(<ReviewNotes caseId={ID} notes={notes} names={names} userId="supervisor-1" canWrite canResolve />);
    expect(screen.queryByRole("button", { name: "Resolve" })).toBeNull();
    cleanup();
    render(<ReviewNotes caseId={ID} notes={notes} names={names} userId="auditor-2" canWrite={false} canResolve={false} />);
    expect(screen.queryByRole("button", { name: "Resolve" })).toBeNull();
  });

  it("reports a refused resolution", async () => {
    actions.resolveReviewNote.mockResolvedValue({ ok: false, status: 409, message: "Review note already resolved" });
    render(<ReviewNotes caseId={ID} notes={notes} names={names} userId="auditor-1" canWrite={false} canResolve />);
    await userEvent.click(screen.getByRole("button", { name: "Resolve" }));
    await userEvent.type(screen.getByLabelText("Resolution"), "Done");
    await userEvent.click(screen.getByRole("button", { name: "Save resolution" }));
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith("Review note already resolved"));
  });
});
