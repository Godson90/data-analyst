import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { WorkpaperView } from "@/lib/api";

const actions = vi.hoisted(() => ({ saveWorkpaper: vi.fn(), recordIndependence: vi.fn() }));
vi.mock("@/app/actions", () => actions);
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

import { toast } from "sonner";
import { AI_DRAFT_LABEL, WorkpaperEditor } from "./workpaper-editor";

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  vi.unstubAllGlobals();
});

const ID = "d".repeat(64);
const names = { "auditor-1": "Dana Reyes" };
const draftOnly: WorkpaperView = { ai_draft: "# Draft\nAmount 100", current: "# Draft\nAmount 100", versions: [], diff: "" };
const edited: WorkpaperView = {
  ai_draft: "# Draft\nAmount 100",
  current: "# Draft\nAmount 120",
  versions: [{ id: 4, author: "auditor-1", body_md: "# Draft\nAmount 120", created_at: "2026-12-28T10:00:00Z" }],
  diff: "--- ai_draft\n+++ current\n@@ -1,2 +1,2 @@\n # Draft\n-Amount 100\n+Amount 120\n",
};

describe("<WorkpaperEditor>", () => {
  it("shows the AI draft read-only with its label", () => {
    render(<WorkpaperEditor caseId={ID} canEdit names={names} initial={draftOnly} />);
    expect(AI_DRAFT_LABEL).toBe("AI-drafted, verify before relying");
    expect(screen.getAllByText(AI_DRAFT_LABEL).length).toBeGreaterThan(0);
    const draft = screen.getByRole("region", { name: "AI draft" });
    expect(draft.textContent).toContain("Amount 100");
    expect(draft.querySelector("textarea")).toBeNull();
    expect(screen.getByText("No versions saved yet; the workpaper is the AI draft.")).toBeTruthy();
    expect(screen.getByText("No changes from the AI draft.")).toBeTruthy();
  });

  it("saves a version and shows the new versions and diff", async () => {
    actions.saveWorkpaper.mockResolvedValue({ ok: true, view: edited });
    render(<WorkpaperEditor caseId={ID} canEdit names={names} initial={draftOnly} />);
    const editor = screen.getByLabelText("Your workpaper") as HTMLTextAreaElement;
    expect(editor.value).toBe("# Draft\nAmount 100");
    const save = screen.getByRole("button", { name: "Save version" }) as HTMLButtonElement;
    expect(save.disabled).toBe(true); // nothing changed yet
    await userEvent.clear(editor);
    await userEvent.type(editor, "# Draft{enter}Amount 120");
    await userEvent.click(save);
    expect(actions.saveWorkpaper).toHaveBeenCalledWith(ID, "# Draft\nAmount 120");
    await waitFor(() => expect(screen.getByText(/Version 1 · Dana Reyes/)).toBeTruthy());
    expect(screen.getByText("-Amount 100").getAttribute("class")).toContain("text-destructive");
    expect(screen.getByText("+Amount 120")).toBeTruthy();
    expect(toast.success).toHaveBeenCalledWith("Workpaper saved");
  });

  it("shows the current text without an editor to readers who cannot edit", () => {
    render(<WorkpaperEditor caseId={ID} canEdit={false} names={names} initial={edited} />);
    expect(screen.queryByLabelText("Your workpaper")).toBeNull();
    expect(screen.queryByRole("button", { name: "Save version" })).toBeNull();
    expect(screen.getByRole("region", { name: /Current workpaper/ }).textContent).toContain("Amount 120");
  });

  it("loads the workpaper through the same-origin route when no initial view is given", async () => {
    const f = vi.fn(async () => new Response(JSON.stringify(edited), { status: 200 }));
    vi.stubGlobal("fetch", f);
    render(<WorkpaperEditor caseId={ID} canEdit names={names} />);
    await waitFor(() => expect((screen.getByLabelText("Your workpaper") as HTMLTextAreaElement).value).toBe("# Draft\nAmount 120"));
    expect(f).toHaveBeenCalledWith(`/api/cases/${ID}/dossier/workpaper`, expect.anything());
  });

  it("reports a failed save", async () => {
    actions.saveWorkpaper.mockResolvedValue({ ok: false, status: 500, message: "Internal error; no change was made" });
    render(<WorkpaperEditor caseId={ID} canEdit names={names} initial={draftOnly} />);
    await userEvent.type(screen.getByLabelText("Your workpaper"), " more");
    await userEvent.click(screen.getByRole("button", { name: "Save version" }));
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith("Internal error; no change was made"));
  });

  it("labels the editor while it still holds the AI draft, without putting the label in the text", async () => {
    actions.saveWorkpaper.mockResolvedValue({ ok: true, view: edited });
    render(<WorkpaperEditor caseId={ID} canEdit names={names} initial={draftOnly} />);
    const editor = screen.getByLabelText("Your workpaper") as HTMLTextAreaElement;
    expect(editor.value).not.toContain(AI_DRAFT_LABEL);
    expect(screen.getAllByText(AI_DRAFT_LABEL)).toHaveLength(2); // the draft and the editor
    await userEvent.type(editor, " more");
    await userEvent.click(screen.getByRole("button", { name: "Save version" }));
    await waitFor(() => expect(screen.getAllByText(AI_DRAFT_LABEL)).toHaveLength(1)); // only the draft
  });

  it("labels the read-only current workpaper while it is still the AI draft", () => {
    render(<WorkpaperEditor caseId={ID} canEdit={false} names={names} initial={draftOnly} />);
    const current = screen.getByRole("region", { name: /Current workpaper/ });
    expect(current.textContent).toContain(AI_DRAFT_LABEL);
    cleanup();
    render(<WorkpaperEditor caseId={ID} canEdit={false} names={names} initial={edited} />);
    expect(screen.getByRole("region", { name: /Current workpaper/ }).textContent).not.toContain(AI_DRAFT_LABEL);
  });
});
