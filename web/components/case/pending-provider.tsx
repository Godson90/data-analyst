"use client";

import { createContext, useContext, useEffect, useState, useSyncExternalStore, type ReactNode } from "react";
import { toast } from "sonner";
import { approveReferral, disposeCase, reassignCase } from "@/app/actions";
import { createPendingStore, type PendingAction, type PendingStore } from "@/lib/pending";
import { needsIndependence, useIndependence } from "./independence-dialog";

/** Window event fired by instrumentation-client.ts when an App Router navigation starts. */
export const NAVIGATION_START = "app:navigation-start";

export const REFERRAL_FORBIDDEN =
  "Not saved: you confirmed this case, verified its claims or already signed off, so another supervisor must approve the referral.";

function failureMessage(action: PendingAction, failure: { status: number; message: string }): string {
  if (needsIndependence({ ok: false, ...failure })) return "Not saved: record an independence statement for this case first.";
  if (action.kind === "referral" && failure.status === 403) return REFERRAL_FORBIDDEN;
  return failure.message;
}

const PendingContext = createContext<PendingStore | null>(null);

function commit(caseId: string, a: PendingAction) {
  if (a.kind === "disposition") return disposeCase(caseId, a.state, a.reason);
  if (a.kind === "referral") return approveReferral(caseId, a.reason);
  return reassignCase(caseId, a.assignee);
}

/**
 * Holds case actions during their undo window, above the page so a pending action
 * survives leaving the case. Navigating sends everything at once; closing or
 * reloading the tab with something unsent asks first.
 */
export function PendingProvider({ children }: { children: ReactNode }) {
  // Disposition and referral need the caller's independence statement: on the API's 409 the
  // dialog opens and the action is sent once more after a statement is recorded. The provider's
  // ask function is stable, so this one is too and the store can keep it.
  const withIndependence = useIndependence();
  const [store] = useState(() =>
    createPendingStore({
      commit: (caseId, a) => withIndependence(caseId, () => commit(caseId, a), { partiesRequired: a.partiesRequired }),
      onError: (_id, action, failure) => toast.error(failureMessage(action, failure)),
    }),
  );

  useEffect(() => {
    const flush = () => void store.flushAll();
    const guard = (e: BeforeUnloadEvent) => {
      if (!store.hasPending()) return;
      e.preventDefault();
      e.returnValue = ""; // older browsers need this to show the prompt
    };
    window.addEventListener(NAVIGATION_START, flush);
    window.addEventListener("beforeunload", guard);
    return () => {
      window.removeEventListener(NAVIGATION_START, flush);
      window.removeEventListener("beforeunload", guard);
    };
  }, [store]);

  return <PendingContext.Provider value={store}>{children}</PendingContext.Provider>;
}

/** The shared pending store, re-rendering the caller whenever pending state changes. */
export function usePendingStore(): PendingStore {
  const store = useContext(PendingContext);
  if (!store) throw new Error("usePendingStore must be used inside <PendingProvider>");
  useSyncExternalStore(store.subscribe, store.snapshot, store.snapshot);
  return store;
}
