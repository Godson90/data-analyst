import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Note } from "@/lib/api";

vi.mock("@/app/actions", () => ({ addNote: vi.fn() }));

import { NotesPanel } from "./notes-panel";

afterEach(cleanup);

const ID = "b".repeat(64);
const names = { "auditor-1": "Dana Reyes", "auditor-2": "Sam Okafor" };

describe("<NotesPanel>", () => {
  it("renders hostile note text as inert literal text", () => {
    const hostile = "<img src=x onerror=alert(1)>";
    const notes: Note[] = [{ author: "auditor-1", created_at: "2026-12-24T10:00:00Z", text: hostile }];
    const { container } = render(<NotesPanel caseId={ID} notes={notes} names={names} canWrite={false} />);
    expect(screen.getByText(hostile)).toBeTruthy();
    expect(container.querySelector("img")).toBeNull();
  });

  it("wraps a 3000-character unbroken string inside a break-words container", () => {
    const long = "x".repeat(3000);
    const notes: Note[] = [{ author: "auditor-1", created_at: "2026-12-24T10:00:00Z", text: long }];
    render(<NotesPanel caseId={ID} notes={notes} names={names} canWrite={false} />);
    const el = screen.getByText(long);
    const wrapper = el.closest(".break-words");
    expect(wrapper).toBeTruthy();
    expect(wrapper!.classList.contains("whitespace-pre-wrap")).toBe(true);
  });

  it("lists notes newest first with the author's display name", () => {
    const notes: Note[] = [
      { author: "auditor-1", created_at: "2026-12-20T10:00:00Z", text: "older" },
      { author: "auditor-2", created_at: "2026-12-23T10:00:00Z", text: "newer" },
    ];
    render(<NotesPanel caseId={ID} notes={notes} names={names} canWrite={false} />);
    const items = screen.getAllByRole("listitem");
    expect(items[0].textContent).toContain("newer");
    expect(items[0].textContent).toContain("Sam Okafor");
    expect(items[1].textContent).toContain("older");
    expect(items[1].textContent).toContain("Dana Reyes");
  });

  it("offers the note box only to people who can write", () => {
    render(<NotesPanel caseId={ID} notes={[]} names={names} canWrite />);
    expect(screen.getByRole("button", { name: "Add note" })).toBeTruthy();
    cleanup();
    render(<NotesPanel caseId={ID} notes={[]} names={names} canWrite={false} />);
    expect(screen.queryByRole("button", { name: "Add note" })).toBeNull();
  });
});
