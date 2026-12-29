import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Claim, DossierRun, DossierState } from "@/lib/api";

vi.mock("@/app/actions", () => ({ requestDossier: vi.fn(), verifyClaim: vi.fn(), saveWorkpaper: vi.fn(), recordIndependence: vi.fn() }));
const router = vi.hoisted(() => ({ refresh: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => router }));
vi.mock("sonner", () => ({ toast: { error: vi.fn(), success: vi.fn() } }));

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
    fireEvent.click(screen.getByRole("button", { name: "Payment P000123" }));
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
    expect(router.refresh).toHaveBeenCalledTimes(1); // the header learns there is a dossier to export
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

  const HOSTILE = ["<img src=x onerror=alert(1)>", "javascript:alert(1)", '" onmouseover="x', "D00001\u202Egpj.exe", "Z".repeat(10_000)];

  it("chips built from hostile citation fields show safe text and carry no payload in any attribute", () => {
    const citations = HOSTILE.flatMap((bad) => [
      { source_type: "document", source_id: bad, page: 1, quote: bad },
      { source_type: "payment", source_id: bad, quote: bad },
      { source_type: bad, source_id: bad, quote: bad },
      { source_type: "vendor", source_id: "V00001", quote: bad },
    ]) as unknown as Claim["citations"];
    const { container } = render(<DossierPanel caseId={ID} canWork initial={ready([claim({ citations })])} />);
    const attrs = [...container.querySelectorAll("*")].flatMap((el) => [...el.attributes].map((a) => a.value));
    for (const bad of HOSTILE) {
      for (const value of attrs) expect(value.includes(bad.slice(0, 20))).toBe(false);
      expect(container.textContent!.includes(bad.slice(0, 20))).toBe(false);
    }
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelectorAll("a")).toHaveLength(0); // no document link for an invalid id
    expect(screen.getAllByText("Document invalid id p.1").length).toBe(HOSTILE.length);
    expect(screen.getAllByText("source invalid id").length).toBe(HOSTILE.length);
    expect(container.querySelector("[title]")).toBeNull();
  });

  it("shows verify controls to a reviewer who may verify and hides them otherwise", () => {
    const verified = claim({ verifications: [{ verifier: "auditor-1", verdict: "agree", note: "", created_at: "2026-12-28T10:00:00Z" }] });
    render(<DossierPanel caseId={ID} canWork canVerify names={{ "auditor-1": "Dana Reyes" }} initial={ready([verified])} />);
    expect(screen.getByRole("group", { name: "Verify this claim" })).toBeTruthy();
    expect(within(screen.getByRole("list", { name: "Verifications" })).getByText("Dana Reyes")).toBeTruthy();
    cleanup();
    render(<DossierPanel caseId={ID} canWork canVerify={false} initial={ready([verified])} />);
    expect(screen.queryByRole("group", { name: "Verify this claim" })).toBeNull();
    expect(screen.getByRole("list", { name: "Verifications" })).toBeTruthy();
  });

  it("has a workpaper tab with the labelled AI draft", async () => {
    vi.useRealTimers();
    const view = { ai_draft: "# wp", current: "# wp", versions: [], diff: "" };
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(view), { status: 200 })));
    render(<DossierPanel caseId={ID} canWork initial={ready([claim({})])} />);
    fireEvent.click(screen.getByRole("tab", { name: "Workpaper" }));
    expect((await screen.findAllByText("AI-drafted, verify before relying")).length).toBe(2); // draft and editor
    expect(screen.getByLabelText("Your workpaper")).toBeTruthy();
  });

  it("labels the AI draft it copies and downloads", async () => {
    vi.useRealTimers();
    const writeText = vi.fn(async () => {});
    vi.stubGlobal("navigator", { ...navigator, clipboard: { writeText } });
    const blobs: Blob[] = [];
    const created = vi.spyOn(URL, "createObjectURL").mockImplementation((b) => {
      blobs.push(b as Blob);
      return "blob:x";
    });
    const revoked = vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    render(<DossierPanel caseId={ID} canWork initial={ready([claim({})])} />);
    fireEvent.click(screen.getByRole("button", { name: "Copy AI draft" }));
    fireEvent.click(screen.getByRole("button", { name: "Download AI draft (.md)" }));
    const expected = "> AI-drafted, verify before relying\n\n# wp";
    expect(writeText).toHaveBeenCalledWith(expected);
    expect(await blobs[0].text()).toBe(expected);
    created.mockRestore();
    revoked.mockRestore();
    click.mockRestore();
  });
});
