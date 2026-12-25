"use client";

import { useFreshness } from "@/lib/use-freshness";

/** Mounts live refresh once for the whole app shell. */
export function Freshness() {
  useFreshness();
  return null;
}
