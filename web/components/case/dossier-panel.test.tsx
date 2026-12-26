import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Claim, DossierRun, DossierState } from "@/lib/api";

vi.mock("@/app/actions", () => ({ requestDossier: vi.fn() }));
vi.mock("sonner", () => ({ toast: { error: vi.fn() } }));

import { DossierPanel } from "./dossier-panel";

const ID = "c".repeat(64);
const BANNER = "AI-drafted from the records below. Verify before relying on it.";

const claim = (over: Partial<Claim>): Claim => ({
  id: "c1", text: "A claim", citations: [], status: "supported", checked: true, ...over,
});
const run = (over: Partial<DossierRun>): DossierRun => ({
  run_id: "r1", status: "succeeded", current_step: null, error: null,
  created_at: "2026-12-25T10:00:00Z", updated_at: "2026-12-25T10:01:00Z", ...over,
});
const ready = (claims: Claim[], placeholder?: string): DossierState => ({
  run: run({}),
  dossier: {
    run_id: "r1", created_at: "2026-12-25T10:01:00Z", workpaper_md: "# wp",
    sections: [{ name: "Summary", claims, placeholder }],
  },
});

beforeEach(() => vi.useFakeTimers());
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("<DossierPanel>", () => {
  it("renders generate button only for case workers", () => {
    render(<DossierPanel caseId={ID} canWork initial={{ run: null, dossier: null }} />);
    expect(screen.getByRole("button", { name: "Generate dossier" })).toBeTruthy();
    cleanup();
    render(<DossierPanel caseId={ID} canWork={false} initial={{ run: null, dossier: null }} />);
    expect(screen.queryByRole("button", { name: "Generate dossier" })).toBeNull();
  });

  it("shows banner on every ready dossier", () => {
    render(<DossierPanel caseId={ID} canWork initial={ready([claim({})])} />);
    expect(screen.getByText(BANNER)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Re-run" })).toBeTruthy();
  });

  it("unsupported claims muted with label", () => {
    render(<DossierPanel caseId={ID} canWork initial={ready([claim({ text: "Shaky", status: "unsupported", checked: false, critic_note: "no source" })])} />);
    expect(screen.getByText("Not supported by the records")).toBeTruthy();
    expect(screen.getByText("Shaky").closest("li")!.className).toContain("text-muted-foreground");
    expect(screen.getByText("no source")).toBeTruthy();
  });

  it("a payment citation chip scrolls to and marks the evidence row", () => {
    const row = document.createElement("tr");
    row.id = "payment-P000123";
    row.scrollIntoView = vi.fn();
    document.body.append(row);
    const cited = claim({ citations: [{ source_type: "payment", source_id: "payment:P000123" }] });
    render(<DossierPanel caseId={ID} canWork initial={ready([cited])} />);
    fireEvent.click(screen.getByRole("button", { name: /payment payment:P000123/ }));
    expect(row.scrollIntoView).toHaveBeenCalled();
    expect(row.getAttribute("data-cited")).toBe("true");
    row.remove();
  });

  it("removed claims hidden until toggled", () => {
    render(<DossierPanel caseId={ID} canWork initial={ready([claim({ text: "Gone", status: "removed", checked: false })])} />);
    expect(screen.queryByText("Gone")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Show removed (1)" }));
    expect(screen.getByText("Gone")).toBeTruthy();
  });

  it("polls while running and stops when succeeded", async () => {
    const done = ready([claim({ text: "Done now" })]);
    const fetchMock = vi.fn(async () => new Response(JSON.stringify(done), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    render(<DossierPanel caseId={ID} canWork initial={{ run: run({ status: "running", current_step: "triage" }), dossier: null }} />);
    expect(screen.getByText("Running: triage")).toBeTruthy();
    expect(fetchMock).not.toHaveBeenCalled();
    await act(async () => { await vi.advanceTimersByTimeAsync(3000); });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock).toHaveBeenCalledWith(`/api/cases/${ID}/dossier`, expect.anything());
    expect(screen.getByText("Done now")).toBeTruthy();
    await act(async () => { await vi.advanceTimersByTimeAsync(10_000); });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("document chip links through same-origin route", () => {
    render(<DossierPanel caseId={ID} canWork initial={ready([claim({ citations: [{ source_type: "document", source_id: "D00007", page: 2 }] })])} />);
    const link = screen.getByRole("link", { name: /D00007/ });
    expect(link.getAttribute("href")).toBe(`/api/cases/${ID}/documents/D00007#page=2`);
    expect(link.getAttribute("target")).toBe("_blank");
  });

  it("renders claim text as inert text", () => {
    const hostile = "<img src=x onerror=alert(1)>";
    const { container } = render(<DossierPanel caseId={ID} canWork initial={ready([claim({ text: hostile })])} />);
    expect(screen.getByText(hostile)).toBeTruthy();
    expect(container.querySelector("img")).toBeNull();
  });
});
