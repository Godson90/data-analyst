import type { CaseState, CaseSummary, Stats } from "./api";

/** Pure helpers behind the dashboard charts. Money stays decimal strings; compare as BigInt cents. */

export const STATE_ORDER: CaseState[] = [
  "open",
  "needs_follow_up",
  "confirmed",
  "referral_pending_second",
  "referral_approved",
  "not_an_exception",
];

const STATE_LABELS: Record<CaseState, string> = {
  open: "Open",
  needs_follow_up: "Follow-up",
  confirmed: "Confirmed",
  referral_pending_second: "Awaiting second sign-off",
  referral_approved: "Referral approved",
  not_an_exception: "Not an exception",
};

export function donutData(byState: Record<string, number>): { state: CaseState; label: string; count: number }[] {
  return STATE_ORDER.map((state) => ({ state, label: STATE_LABELS[state], count: byState[state] ?? 0 }));
}

/** Decimal string to integer cents (truncating beyond 2 places); malformed input is 0. */
export function toCents(amount: string): bigint {
  const m = /^(-)?(\d+)(?:\.(\d*))?$/.exec(amount);
  if (!m) return 0n;
  const cents = BigInt(m[2] + ((m[3] ?? "") + "00").slice(0, 2));
  return m[1] ? -cents : cents;
}

export type HeatCell = { amount: string; level: 0 | 1 | 2 | 3 | 4 };

export function cellKey(agency: string, rule: string): string {
  return `${agency}\u0000${rule}`;
}

export function heatmapGrid(agencyRule: Stats["agency_rule"]): {
  agencies: string[];
  rules: string[];
  cells: Record<string, HeatCell>;
} {
  const agencies = [...new Set(agencyRule.map((r) => r.agency))].sort();
  const rules = [...new Set(agencyRule.map((r) => r.rule_id))].sort();
  const cells: Record<string, HeatCell> = {};
  const positive: bigint[] = [];
  for (const r of agencyRule) {
    cells[cellKey(r.agency, r.rule_id)] = { amount: r.amount, level: 0 };
    const cents = toCents(r.amount);
    if (cents > 0n) positive.push(cents);
  }
  positive.sort((a, b) => (a < b ? -1 : a > b ? 1 : 0));
  const n = positive.length;
  for (const r of agencyRule) {
    const cents = toCents(r.amount);
    if (cents <= 0n) continue;
    const rank = positive.indexOf(cents); // equal amounts share the lowest rank
    cells[cellKey(r.agency, r.rule_id)].level = (1 + Math.floor((rank * 4) / n)) as 1 | 2 | 3 | 4;
  }
  return { agencies, rules, cells };
}

export function confirmRateLabel(rate: number | null): string {
  return rate === null ? "—" : `${Math.round(rate * 100)}%`;
}

const ATTENTION_STATES = new Set<CaseState>(["open", "needs_follow_up"]);

export function attention(cases: CaseSummary[], limit = 5): CaseSummary[] {
  return cases
    .filter((c) => ATTENTION_STATES.has(c.state))
    .sort((a, b) => {
      if (b.score !== a.score) return b.score - a.score;
      const ca = toCents(a.amount_at_risk);
      const cb = toCents(b.amount_at_risk);
      return ca === cb ? 0 : cb > ca ? 1 : -1;
    })
    .slice(0, limit);
}

export function greeting(now: Date): "Good morning" | "Good afternoon" | "Good evening" {
  const h = now.getHours();
  return h < 12 ? "Good morning" : h < 17 ? "Good afternoon" : "Good evening";
}

/** Cents back to a 2-place decimal string. */
export function centsToString(cents: bigint): string {
  const neg = cents < 0n;
  const abs = (neg ? -cents : cents).toString().padStart(3, "0");
  return `${neg ? "-" : ""}${abs.slice(0, -2)}.${abs.slice(-2)}`;
}

/** Chart geometry only: a plotting number. Display always uses the original string. */
export function plotValue(amount: string): number {
  return Number(toCents(amount)) / 100;
}

export type Filters = { rule?: string; agency?: string; vendor?: string };

/** Narrow cases by the evidence-free fields (rule and vendor). */
export function filterCases(cases: CaseSummary[], f: Filters): CaseSummary[] {
  return cases.filter((c) => (!f.rule || c.rule_id === f.rule) && (!f.vendor || c.entity_key === f.vendor));
}

/** Flagged exposure excludes dismissed cases, matching api/stats.py. */
export function flaggedCases(cases: CaseSummary[], f: Filters): CaseSummary[] {
  return filterCases(cases, f).filter((c) => c.state !== "not_an_exception");
}

function sumBy(cases: CaseSummary[], keyOf: (c: CaseSummary) => string) {
  const groups = new Map<string, { count: number; cents: bigint }>();
  for (const c of cases) {
    const g = groups.get(keyOf(c)) ?? { count: 0, cents: 0n };
    g.count += 1;
    g.cents += toCents(c.amount_at_risk);
    groups.set(keyOf(c), g);
  }
  return [...groups.entries()]
    .map(([k, g]) => ({ id: k, count: g.count, amount: centsToString(g.cents), cents: g.cents }))
    .sort((a, b) => (a.cents === b.cents ? a.id.localeCompare(b.id) : a.cents > b.cents ? -1 : 1));
}

export function vendorExposure(
  cases: CaseSummary[],
  names: Map<string, string | null>,
  limit = 10,
): Stats["top_vendors"] {
  return sumBy(cases, (c) => c.entity_key)
    .slice(0, limit)
    .map((r) => ({ vendor_id: r.id, name: names.get(r.id) ?? null, count: r.count, amount: r.amount }));
}

export function ruleExposure(cases: CaseSummary[]): Stats["by_rule"] {
  return sumBy(cases, (c) => c.rule_id).map((r) => ({ rule_id: r.id, count: r.count, amount: r.amount }));
}

export function stateCounts(cases: CaseSummary[]): Record<string, number> {
  const out: Record<string, number> = {};
  for (const c of cases) out[c.state] = (out[c.state] ?? 0) + 1;
  return out;
}
