import { cleanup, render } from "@testing-library/react";
import { act } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

const actions = vi.hoisted(() => ({
  disposeCase: vi.fn(async () => ({ ok: true })),
  approveReferral: vi.fn(),
  reassignCase: vi.fn(),
}));
vi.mock("@/app/actions", () => actions);
vi.mock("sonner", () => ({ toast: { error: vi.fn() } }));

import { PendingProvider, usePendingStore } from "./pending-provider";

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("PendingProvider", () => {
  it("sends scheduled actions at once when a navigation starts", async () => {
    let store!: ReturnType<typeof usePendingStore>;
    function Grab() {
      store = usePendingStore();
      return null;
    }
    render(
      <PendingProvider>
        <Grab />
      </PendingProvider>,
    );
    act(() => {
      store.schedule("c1", { kind: "disposition", state: "confirmed", reason: "Confirmed", label: "Confirmed" });
    });
    expect(actions.disposeCase).not.toHaveBeenCalled();
    await act(async () => {
      window.dispatchEvent(new Event("app:navigation-start"));
    });
    expect(actions.disposeCase).toHaveBeenCalledWith("c1", "confirmed", "Confirmed");
    expect(store.hasPending()).toBe(false);
  });
});
