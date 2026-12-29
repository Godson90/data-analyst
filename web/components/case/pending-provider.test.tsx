import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { act } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

const actions = vi.hoisted(() => ({
  disposeCase: vi.fn(async () => ({ ok: true })),
  approveReferral: vi.fn(),
  reassignCase: vi.fn(),
  recordIndependence: vi.fn(async () => ({ ok: true })),
}));
vi.mock("@/app/actions", () => actions);
vi.mock("sonner", () => ({ toast: { error: vi.fn() } }));
import { toast } from "sonner";

import { IndependenceProvider } from "./independence-dialog";
import { PendingProvider, REFERRAL_FORBIDDEN, usePendingStore } from "./pending-provider";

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

  it("asks for the independence statement on the API's 409 and then sends the action again", async () => {
    actions.disposeCase
      .mockResolvedValueOnce({ ok: false, status: 409, message: "Independence statement required" } as never)
      .mockResolvedValueOnce({ ok: true });
    let store!: ReturnType<typeof usePendingStore>;
    function Grab() {
      store = usePendingStore();
      return null;
    }
    render(
      <IndependenceProvider>
        <PendingProvider>
          <Grab />
        </PendingProvider>
      </IndependenceProvider>,
    );
    act(() => {
      store.schedule("c1", { kind: "disposition", state: "confirmed", reason: "Confirmed", label: "Confirmed", partiesRequired: true });
    });
    act(() => void store.flushAll());
    const dialog = await screen.findByRole("dialog", { name: "Independence statement" });
    await userEvent.type(within(dialog).getByLabelText("Statement"), "No relationship.");
    await userEvent.type(within(dialog).getByLabelText(/Parties checked/), "Vendor V00001");
    await userEvent.click(within(dialog).getByRole("button", { name: "Record statement" }));
    await waitFor(() => expect(actions.disposeCase).toHaveBeenCalledTimes(2));
    expect(actions.recordIndependence).toHaveBeenCalledWith("c1", "No relationship.", ["Vendor V00001"]);
    await waitFor(() => expect(store.hasPending()).toBe(false));
  });

  it("explains a refused referral approval (403)", async () => {
    actions.approveReferral.mockResolvedValue({ ok: false, status: 403, message: "Forbidden" } as never);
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
      store.schedule("c1", { kind: "referral", reason: "ok", label: "Referral approved" });
    });
    await act(async () => {
      await store.flushAll();
    });
    expect(toast.error).toHaveBeenCalledWith(REFERRAL_FORBIDDEN);
  });
});
