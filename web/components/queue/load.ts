import "server-only";
import { ApiError, listCases, listUsers, type CaseSummary } from "@/lib/api";

export type Loaded =
  | { ok: true; cases: CaseSummary[] }
  | { ok: false; forbidden: boolean; title: string; body: string };

/** Fetch cases and turn API failures into something a page can show. */
export async function loadCases(): Promise<Loaded> {
  try {
    return { ok: true, cases: await listCases() };
  } catch (e) {
    if (e instanceof ApiError && e.status === 403) return { ok: false, forbidden: true, title: "", body: "" };
    if (e instanceof ApiError && e.status === 401) {
      return { ok: false, forbidden: false, title: "Session expired", body: "Your session has expired; reload to sign in again." };
    }
    return { ok: false, forbidden: false, title: "Cases unavailable", body: "The case service could not be reached. Try again shortly." };
  }
}

/** user id to display name; empty when the list cannot be read. */
export async function loadUserNames(): Promise<Record<string, string>> {
  try {
    return Object.fromEntries((await listUsers()).map((u) => [u.user_id, u.display_name]));
  } catch {
    return {};
  }
}
