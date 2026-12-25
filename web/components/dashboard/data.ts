import "server-only";
import { cache } from "react";
import { getStats, listCases, listUsers } from "@/lib/api";

// One request per page render, shared by every panel that needs it. A failure is
// rethrown to each panel separately, so each shows its own error state.
export const stats = cache(getStats);
export const cases = cache(listCases);
export const users = cache(listUsers);
