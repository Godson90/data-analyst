import type { CaseSummary } from "./api";
import { toCents } from "./charts";

/** Pure helpers behind the case tables: filter, sort, paginate, saved views and URL params. */

export type QueueFilter = {
  q?: string;
  rules?: string[];
  states?: string[];
  minScore?: number;
  minAmount?: string;
  vendor?: string;
  assignee?: string;
};

export type SortKey = "score" | "amount" | "rule" | "state" | "vendor";
export type SortDir = "asc" | "desc";

export const PAGE_SIZE = 50;

export function applyFilter(
  cases: CaseSummary[],
  f: QueueFilter,
  shortIdMap: Map<string, string>,
): CaseSummary[] {
  const q = f.q?.trim().toLowerCase();
  const min = f.minAmount && /\d/.test(f.minAmount) ? toCents(f.minAmount) : null;
  return cases.filter((c) => {
    if (q) {
      const hit =
        (shortIdMap.get(c.case_id) ?? "").toLowerCase().includes(q) ||
        c.case_id.toLowerCase().startsWith(q) ||
        c.entity_key.toLowerCase().includes(q) ||
        c.rule_id.toLowerCase().includes(q);
      if (!hit) return false;
    }
    if (f.rules?.length && !f.rules.includes(c.rule_id)) return false;
    if (f.states?.length && !f.states.includes(c.state)) return false;
    if (f.minScore !== undefined && c.score < f.minScore) return false;
    if (min !== null && toCents(c.amount_at_risk) < min) return false;
    if (f.vendor && c.entity_key !== f.vendor) return false;
    if (f.assignee && !c.assignees.includes(f.assignee)) return false;
    return true;
  });
}

function compare(a: CaseSummary, b: CaseSummary, by: SortKey): number {
  switch (by) {
    case "score":
      return a.score - b.score;
    case "amount": {
      const x = toCents(a.amount_at_risk);
      const y = toCents(b.amount_at_risk);
      return x === y ? 0 : x < y ? -1 : 1;
    }
    case "rule":
      return a.rule_id.localeCompare(b.rule_id);
    case "state":
      return a.state.localeCompare(b.state);
    case "vendor":
      return a.entity_key.localeCompare(b.entity_key);
  }
}

/** Stable: ties keep their input order in both directions. */
export function sortCases(cases: CaseSummary[], by: SortKey, dir: SortDir): CaseSummary[] {
  const sign = dir === "asc" ? 1 : -1;
  return cases
    .map((c, i) => ({ c, i }))
    .sort((a, b) => sign * compare(a.c, b.c, by) || a.i - b.i)
    .map((x) => x.c);
}

export function paginate<T>(items: T[], page: number, size = PAGE_SIZE): T[] {
  const p = Math.max(1, Math.floor(page) || 1);
  return items.slice((p - 1) * size, p * size);
}

export function pageCount(total: number, size = PAGE_SIZE): number {
  return Math.max(1, Math.ceil(total / size));
}

/* ---- saved views ---- */

export type SavedView = { name: string; filter: QueueFilter; builtIn?: boolean };

export const DEFAULT_VIEW: SavedView = {
  name: "High score, open",
  filter: { minScore: 0.9, states: ["open", "needs_follow_up"] },
  builtIn: true,
};

const STORAGE_NAME = "workbench.savedViews";

function read(): SavedView[] {
  try {
    const raw = globalThis.localStorage?.getItem(STORAGE_NAME);
    const parsed: unknown = raw ? JSON.parse(raw) : [];
    if (!Array.isArray(parsed)) return [];
    return parsed.filter(
      (v): v is SavedView =>
        typeof v === "object" &&
        v !== null &&
        typeof (v as SavedView).name === "string" &&
        typeof (v as SavedView).filter === "object",
    );
  } catch {
    return [];
  }
}

function write(views: SavedView[]): void {
  try {
    globalThis.localStorage?.setItem(STORAGE_NAME, JSON.stringify(views));
  } catch {
    // storage unavailable or full: views just do not persist
  }
}

export const SavedViews = {
  /** The built-in view first, then the user's own. */
  load(): SavedView[] {
    return [DEFAULT_VIEW, ...read().filter((v) => v.name !== DEFAULT_VIEW.name)];
  },
  save(name: string, filter: QueueFilter): void {
    const n = name.trim();
    if (!n || n === DEFAULT_VIEW.name) return;
    write([...read().filter((v) => v.name !== n), { name: n, filter }]);
  },
  remove(name: string): void {
    write(read().filter((v) => v.name !== name));
  },
};

/* ---- URL params ---- */

export type TableParams = { filter: QueueFilter; sort: SortKey; dir: SortDir; page: number };

const SORT_KEYS: SortKey[] = ["score", "amount", "rule", "state", "vendor"];
const OWNED_PARAMS = ["q", "rules", "states", "minScore", "minAmount", "vendor", "assignee", "sort", "dir", "page"];

const list = (s: string | null) => (s ? s.split(",").filter(Boolean) : undefined);

export function parseParams(sp: URLSearchParams): TableParams {
  const f: QueueFilter = {};
  const q = sp.get("q");
  if (q) f.q = q;
  const rules = list(sp.get("rules"));
  if (rules) f.rules = rules;
  const states = list(sp.get("states"));
  if (states) f.states = states;
  const ms = sp.get("minScore");
  if (ms !== null && ms !== "" && Number.isFinite(Number(ms))) f.minScore = Number(ms);
  const ma = sp.get("minAmount");
  if (ma) f.minAmount = ma;
  const vendor = sp.get("vendor");
  if (vendor) f.vendor = vendor;
  const assignee = sp.get("assignee");
  if (assignee) f.assignee = assignee;
  const sort = sp.get("sort");
  const page = Number(sp.get("page"));
  return {
    filter: f,
    sort: SORT_KEYS.includes(sort as SortKey) ? (sort as SortKey) : "score",
    dir: sp.get("dir") === "asc" ? "asc" : "desc",
    page: Number.isInteger(page) && page >= 1 ? page : 1,
  };
}

/** Writes table state over `base`, keeping unrelated params (such as a tab) and omitting defaults. */
export function toParams(t: TableParams, base?: URLSearchParams): URLSearchParams {
  const sp = new URLSearchParams(base);
  for (const name of OWNED_PARAMS) sp.delete(name);
  const f = t.filter;
  if (f.q) sp.set("q", f.q);
  if (f.rules?.length) sp.set("rules", f.rules.join(","));
  if (f.states?.length) sp.set("states", f.states.join(","));
  if (f.minScore !== undefined) sp.set("minScore", String(f.minScore));
  if (f.minAmount) sp.set("minAmount", f.minAmount);
  if (f.vendor) sp.set("vendor", f.vendor);
  if (f.assignee) sp.set("assignee", f.assignee);
  if (t.sort !== "score") sp.set("sort", t.sort);
  if (t.dir !== "desc") sp.set("dir", t.dir);
  if (t.page > 1) sp.set("page", String(t.page));
  return sp;
}
