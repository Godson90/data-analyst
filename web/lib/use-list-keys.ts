"use client";

import { useCallback, useEffect, useRef, useState } from "react";

/** Enter on a focused control belongs to that control, not to the list. */
const INTERACTIVE = 'a, button, summary, [role="button"], [tabindex]:not([tabindex="-1"])';

export function isTyping(target: EventTarget | null): boolean {
  if (!(target instanceof Element)) return false;
  return target.closest("input, textarea, select, [contenteditable]") !== null;
}

function isDisplayed(el: HTMLElement): boolean {
  return el.getClientRects().length > 0;
}

function onControl(target: EventTarget | null): boolean {
  return target instanceof Element && target.closest(INTERACTIVE) !== null;
}

/**
 * J/K move a highlighted row (clamped), Enter opens it. Ignored while typing in a field.
 * Spread `rowProps(i)` on each row for `aria-selected` and scroll-into-view.
 */
export function useListKeys({
  count,
  onOpen,
  requireShown = false,
}: {
  count: number;
  onOpen: (index: number) => void;
  /** Ignore keys while none of the rows is displayed (a list that CSS hides at this width). */
  requireShown?: boolean;
}) {
  const [raw, setRaw] = useState(-1);
  const index = Math.min(raw, count - 1);
  const indexRef = useRef(index);
  const onOpenRef = useRef(onOpen);
  // A row can be rendered twice (table and cards); CSS shows one of them.
  const rows = useRef(new Map<number, Set<HTMLElement>>());
  const shown = useRef(requireShown);

  useEffect(() => {
    indexRef.current = index;
    onOpenRef.current = onOpen;
    shown.current = requireShown;
  });

  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (event.metaKey || event.ctrlKey || event.altKey || isTyping(event.target)) return;
      if (shown.current && ![...rows.current.values()].some((set) => [...set].some(isDisplayed))) return;
      const pressed = event["key"];
      if (pressed === "j") setRaw(Math.min(indexRef.current + 1, count - 1));
      else if (pressed === "k") setRaw(Math.max(indexRef.current - 1, 0));
      else if (pressed === "Enter" && indexRef.current >= 0 && !onControl(event.target)) onOpenRef.current(indexRef.current);
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [count]);

  useEffect(() => {
    [...(rows.current.get(index) ?? [])].find(isDisplayed)?.scrollIntoView?.({ block: "nearest" });
  }, [index]);

  const rowProps = useCallback(
    (i: number) => ({
      "aria-selected": i === index,
      ref: (el: HTMLElement | null) => {
        if (!el) return;
        const set = rows.current.get(i) ?? new Set<HTMLElement>();
        set.add(el);
        rows.current.set(i, set);
        return () => {
          set.delete(el);
        };
      },
    }),
    [index],
  );

  return { index, rowProps };
}
