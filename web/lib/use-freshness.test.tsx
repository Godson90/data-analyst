import { cleanup, fireEvent, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const refresh = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh }) }));
const store = vi.hoisted(() => ({ hasPending: vi.fn(() => false) }));
vi.mock("@/components/case/pending-provider", () => ({ usePendingStore: () => store }));

import { useFreshness } from "./use-freshness";

function Harness() {
  useFreshness();
  return null;
}

function setVisibility(state: "visible" | "hidden") {
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => state });
}

beforeEach(() => {
  vi.useFakeTimers();
  setVisibility("visible");
  store.hasPending.mockReturnValue(false);
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.clearAllMocks();
});

describe("useFreshness", () => {
  it("refreshes when the window gains focus", () => {
    render(<Harness />);
    fireEvent.focus(window);
    expect(refresh).toHaveBeenCalledTimes(1);
  });

  it("refreshes every 30 seconds while visible", () => {
    render(<Harness />);
    vi.advanceTimersByTime(29_999);
    expect(refresh).not.toHaveBeenCalled();
    vi.advanceTimersByTime(1);
    expect(refresh).toHaveBeenCalledTimes(1);
    vi.advanceTimersByTime(30_000);
    expect(refresh).toHaveBeenCalledTimes(2);
  });

  it("does not refresh while the tab is hidden", () => {
    setVisibility("hidden");
    render(<Harness />);
    vi.advanceTimersByTime(60_000);
    fireEvent.focus(window);
    expect(refresh).not.toHaveBeenCalled();
  });

  it("does not refresh while an action is pending", () => {
    store.hasPending.mockReturnValue(true);
    render(<Harness />);
    vi.advanceTimersByTime(60_000);
    fireEvent.focus(window);
    expect(refresh).not.toHaveBeenCalled();
  });

  it("stops refreshing after unmount", () => {
    const { unmount } = render(<Harness />);
    unmount();
    vi.advanceTimersByTime(60_000);
    fireEvent.focus(window);
    expect(refresh).not.toHaveBeenCalled();
  });
});
