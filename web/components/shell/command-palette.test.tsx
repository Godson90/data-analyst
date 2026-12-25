import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));

import { CommandPalette } from "./command-palette";

const HREF = "/cases/cdbb69" + "0".repeat(58);
const fetchMock = vi.fn();

beforeAll(() => {
  // cmdk measures and scrolls; jsdom has neither.
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
  Element.prototype.scrollIntoView ??= () => {};
});
beforeEach(() => {
  fetchMock.mockImplementation(async (url: string) => ({
    ok: true,
    json: async () => ({
      results: url.includes("q=cdbb") ? [{ type: "case", label: "AUD-CDBB69 · Acme · R1", href: HREF }] : [],
    }),
  }));
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

const press = (target: Element | Window, init: KeyboardEventInit) => fireEvent.keyDown(target, init);

describe("CommandPalette", () => {
  it("opens with the meta+K shortcut and the header trigger", () => {
    render(<CommandPalette />);
    expect(screen.queryByRole("dialog")).toBeNull();
    press(window, { key: "k", metaKey: true });
    expect(screen.getByRole("dialog")).toBeTruthy();
    cleanup();
    render(<CommandPalette />);
    fireEvent.click(screen.getByRole("button", { name: /search/i }));
    expect(screen.getByRole("dialog")).toBeTruthy();
  });

  it("finds a case by short id and navigates on Enter", async () => {
    render(<CommandPalette />);
    press(window, { key: "k", ctrlKey: true });
    const input = screen.getByPlaceholderText(/search cases/i);
    fireEvent.change(input, { target: { value: "cdbb" } });
    await waitFor(() => expect(screen.getByText("AUD-CDBB69 · Acme · R1")).toBeTruthy());
    expect(fetchMock).toHaveBeenLastCalledWith("/api/search?q=cdbb", expect.anything());
    press(input, { key: "Enter" });
    expect(push).toHaveBeenCalledWith(HREF);
  });

  it("still opens with meta+K when focus is inside an input", () => {
    render(
      <>
        <input aria-label="elsewhere" />
        <CommandPalette />
      </>,
    );
    press(screen.getByLabelText("elsewhere"), { key: "k", metaKey: true });
    expect(screen.getByRole("dialog")).toBeTruthy();
  });

  it("opens on / and shows help on ? only when not typing", () => {
    render(
      <>
        <input aria-label="elsewhere" />
        <CommandPalette />
      </>,
    );
    const field = screen.getByLabelText("elsewhere");
    press(field, { key: "/" });
    press(field, { key: "?" });
    expect(screen.queryByRole("dialog")).toBeNull();
    press(window, { key: "?" });
    expect(screen.getByText("Keyboard shortcuts")).toBeTruthy();
  });

  it("opens the search with / from the page", () => {
    render(<CommandPalette />);
    press(window, { key: "/" });
    expect(screen.getByPlaceholderText(/search cases/i)).toBeTruthy();
  });
});
