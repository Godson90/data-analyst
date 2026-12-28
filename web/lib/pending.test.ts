import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createPendingStore, type CommitResult, type PendingAction } from "./pending";

const CONFIRM: PendingAction = { kind: "disposition", state: "confirmed", reason: "Confirmed", label: "Confirmed" };
const okResult = { ok: true } as CommitResult;

beforeEach(() => {
  vi.useFakeTimers();
});
afterEach(() => {
  vi.useRealTimers();
});

describe("createPendingStore", () => {
  it("commits once, after 5000 ms", async () => {
    const commit = vi.fn(async () => okResult);
    const store = createPendingStore({ commit });
    store.schedule("c1", CONFIRM);
    expect(store.pendingFor("c1")).toEqual(CONFIRM);
    expect(store.hasPending()).toBe(true);

    await vi.advanceTimersByTimeAsync(4999);
    expect(commit).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    expect(commit).toHaveBeenCalledTimes(1);
    expect(commit).toHaveBeenCalledWith("c1", CONFIRM);

    await vi.advanceTimersByTimeAsync(10_000);
    expect(commit).toHaveBeenCalledTimes(1);
    expect(store.pendingFor("c1")).toBeUndefined();
    expect(store.hasPending()).toBe(false);
  });

  it("never commits an action undone inside the window", async () => {
    const commit = vi.fn(async () => okResult);
    const store = createPendingStore({ commit });
    const token = store.schedule("c1", CONFIRM);
    await vi.advanceTimersByTimeAsync(3000);
    store.undo(token);
    expect(store.pendingFor("c1")).toBeUndefined();
    expect(store.hasPending()).toBe(false);
    await vi.advanceTimersByTimeAsync(10_000);
    expect(commit).not.toHaveBeenCalled();
  });

  it("undo after flushAll returns false and the commit is still sent", async () => {
    const commit = vi.fn(async () => okResult);
    const store = createPendingStore({ commit });
    const token = store.schedule("c1", CONFIRM);
    await store.flushAll();
    expect(store.undo(token)).toBe(false);
    expect(commit).toHaveBeenCalledTimes(1);
    expect(commit).toHaveBeenCalledWith("c1", CONFIRM);
  });

  it("undo inside the window returns true", () => {
    const store = createPendingStore({ commit: async () => okResult });
    expect(store.undo(store.schedule("c1", CONFIRM))).toBe(true);
  });

  it("fires the on-send hook when the timer sends the action", async () => {
    const onSend = vi.fn();
    const store = createPendingStore({ commit: async () => okResult });
    store.schedule("c1", CONFIRM, { onSend });
    await vi.advanceTimersByTimeAsync(4999);
    expect(onSend).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    expect(onSend).toHaveBeenCalledTimes(1);
  });

  it("fires the on-send hook when flushAll sends the action, and not after undo", async () => {
    const sent = vi.fn();
    const undone = vi.fn();
    const store = createPendingStore({ commit: async () => okResult });
    store.schedule("c1", CONFIRM, { onSend: sent });
    store.undo(store.schedule("c2", CONFIRM, { onSend: undone }));
    await store.flushAll();
    expect(sent).toHaveBeenCalledTimes(1);
    expect(undone).not.toHaveBeenCalled();
  });

  it("flushAll commits immediately", async () => {
    const commit = vi.fn(async () => okResult);
    const store = createPendingStore({ commit });
    store.schedule("c1", CONFIRM);
    store.schedule("c2", { kind: "referral", reason: "ok", label: "Referral approved" });
    await store.flushAll();
    expect(commit).toHaveBeenCalledTimes(2);
    expect(store.hasPending()).toBe(false);
    await vi.advanceTimersByTimeAsync(10_000);
    expect(commit).toHaveBeenCalledTimes(2);
  });

  it("rolls back and reports the API's message when the commit is rejected (409)", async () => {
    const message = "Transition not allowed from the current state";
    const commit = vi.fn(async (): Promise<CommitResult> => ({ ok: false, status: 409, message }));
    const onError = vi.fn();
    const store = createPendingStore({ commit, onError });
    store.schedule("c1", CONFIRM);
    expect(store.pendingFor("c1")).toEqual(CONFIRM);
    await vi.advanceTimersByTimeAsync(5000);
    expect(store.pendingFor("c1")).toBeUndefined();
    expect(onError).toHaveBeenCalledWith("c1", CONFIRM, { status: 409, message });
  });

  it("rolls back with the fallback message when the commit throws", async () => {
    const commit = vi.fn(async (): Promise<CommitResult> => {
      throw new Error("network down");
    });
    const onError = vi.fn();
    const store = createPendingStore({ commit, onError });
    store.schedule("c1", CONFIRM);
    await store.flushAll();
    expect(store.pendingFor("c1")).toBeUndefined();
    expect(onError).toHaveBeenCalledWith("c1", CONFIRM, {
      status: 0,
      message: "The change could not be saved.",
    });
  });

  it("notifies subscribers when pending state changes", async () => {
    const store = createPendingStore({ commit: async () => okResult });
    const listener = vi.fn();
    const unsubscribe = store.subscribe(listener);
    const token = store.schedule("c1", CONFIRM);
    store.undo(token);
    expect(listener).toHaveBeenCalledTimes(2);
    unsubscribe();
    store.schedule("c1", CONFIRM);
    expect(listener).toHaveBeenCalledTimes(2);
  });

  it("commits actions for the same case in the order they were taken", async () => {
    const order: string[] = [];
    const store = createPendingStore({
      commit: async (_id, a) => {
        order.push(a.label);
        return okResult;
      },
    });
    store.schedule("c1", CONFIRM);
    store.schedule("c1", { kind: "referral", reason: "ok", label: "Referral approved" });
    expect(store.pendingFor("c1")?.label).toBe("Referral approved");
    await store.flushAll();
    expect(order).toEqual(["Confirmed", "Referral approved"]);
  });
});
