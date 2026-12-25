"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";
import { usePendingStore } from "@/components/case/pending-provider";

/**
 * Re-fetches the current page's server data on window focus and on a timer while the
 * tab is visible. Skipped while a case action waits out its undo window, so the
 * optimistic state is never replaced by stale server data.
 */
export function useFreshness(intervalMs = 30000) {
  const router = useRouter();
  const store = usePendingStore();

  useEffect(() => {
    const refresh = () => {
      if (document.visibilityState !== "visible" || store.hasPending()) return;
      router.refresh();
    };
    const timer = setInterval(refresh, intervalMs);
    window.addEventListener("focus", refresh);
    return () => {
      clearInterval(timer);
      window.removeEventListener("focus", refresh);
    };
  }, [router, store, intervalMs]);
}
