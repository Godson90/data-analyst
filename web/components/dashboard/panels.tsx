import Link from "next/link";
import { attention, filterCases, flaggedCases, ruleExposure, stateCounts, vendorExposure, type Filters } from "@/lib/charts";
import { AgencyHeatmap } from "./agency-heatmap";
import { AttentionList } from "./attention-list";
import { cases, stats, users } from "./data";
import { AmountAtRiskKpi, ConfirmRateKpi, OpenCasesKpi, ReferralsKpi } from "./kpi-cards";
import { ExposureTrend } from "./exposure-trend";
import { Panel } from "./panel";
import { StateDonut } from "./state-donut";
import { ExposureBars } from "./top-vendors";

export const EXPOSURE_NOTE = "Flagged exposure; findings may overlap across rules";

/** Each panel below fetches for itself, so one failure leaves the rest of the page intact. */

async function AmountAtRisk() {
  const s = await stats();
  return <AmountAtRiskKpi totals={s.totals} monthly={s.monthly} />;
}
async function OpenCases() {
  return <OpenCasesKpi totals={(await stats()).totals} />;
}
async function ConfirmRate() {
  return <ConfirmRateKpi totals={(await stats()).totals} />;
}
async function Referrals() {
  return <ReferralsKpi totals={(await stats()).totals} />;
}

export function KpiRow() {
  return (
    <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
      <Panel title="Amount at risk" className="bg-linear-to-br from-chart-1/15 to-card" skeletonClassName="h-14">
        <AmountAtRisk />
      </Panel>
      <Panel title="Open cases" skeletonClassName="h-14"><OpenCases /></Panel>
      <Panel title="Confirm rate" skeletonClassName="h-14"><ConfirmRate /></Panel>
      <Panel title="Referrals approved" skeletonClassName="h-14"><Referrals /></Panel>
    </div>
  );
}

async function Donut({ filters }: { filters?: Filters }) {
  if (filters) return <StateDonut byState={stateCounts(filterCases(await cases(), filters))} />;
  return <StateDonut byState={(await stats()).totals.by_state} />;
}
export function StatePanel({ filters }: { filters?: Filters }) {
  return (
    <Panel title="Cases by state" skeletonClassName="h-28"><Donut filters={filters} /></Panel>
  );
}

async function Vendors({ filters, limit }: { filters?: Filters; limit: number }) {
  let top;
  if (filters) {
    const s = await stats().catch(() => null); // names are optional
    const names = new Map((s?.top_vendors ?? []).map((v) => [v.vendor_id, v.name]));
    top = vendorExposure(flaggedCases(await cases(), filters), names, limit);
  } else {
    top = (await stats()).top_vendors.slice(0, limit);
  }
  return <ExposureBars noun="Exposure by vendor" items={top.map((v) => ({ id: v.vendor_id, label: v.name ?? v.vendor_id, amount: v.amount }))} />;
}
export function VendorsPanel({ filters, limit = 6 }: { filters?: Filters; limit?: number }) {
  return (
    <Panel title="Top vendors by exposure" subtitle={EXPOSURE_NOTE} skeletonClassName="h-40">
      <Vendors filters={filters} limit={limit} />
    </Panel>
  );
}

async function Heatmap({ filters }: { filters?: Filters }) {
  const rows = (await stats()).agency_rule.filter(
    (r) => (!filters?.agency || r.agency === filters.agency) && (!filters?.rule || r.rule_id === filters.rule),
  );
  return <AgencyHeatmap rows={rows} />;
}
export function HeatmapPanel({ filters, className }: { filters?: Filters; className?: string }) {
  return (
    <Panel title="Risk heatmap · agency × rule" subtitle={EXPOSURE_NOTE} className={className} skeletonClassName="h-32">
      <Heatmap filters={filters} />
    </Panel>
  );
}

async function ByRule({ filters }: { filters?: Filters }) {
  const rows = filters
    ? ruleExposure(flaggedCases(await cases(), filters))
    : (await stats()).by_rule;
  return <ExposureBars noun="Exposure by rule" items={rows.map((r) => ({ id: r.rule_id, label: r.rule_id, amount: r.amount }))} />;
}
export function RulesPanel({ filters }: { filters?: Filters }) {
  return (
    <Panel title="Exposure by rule" subtitle={EXPOSURE_NOTE} skeletonClassName="h-40">
      <ByRule filters={filters} />
    </Panel>
  );
}

async function Monthly() {
  const monthly = (await stats()).monthly;
  if (monthly.length === 0) return <p className="text-sm text-muted-foreground">No dated payments to chart.</p>;
  return <ExposureTrend data={monthly} />;
}
export function MonthlyPanel({ subtitle }: { subtitle?: string }) {
  return (
    <Panel title="Monthly exposure" subtitle={subtitle ?? "By payment month"} skeletonClassName="h-64">
      <Monthly />
    </Panel>
  );
}

async function Attention() {
  return <AttentionList items={attention(await cases(), 5)} />;
}
export function AttentionPanel() {
  return (
    <Panel title="Needs your attention" skeletonClassName="h-40">
      <Attention />
      <Link href="/queue" className="mt-2 inline-block text-sm text-primary underline-offset-2 hover:underline">
        Open my queue →
      </Link>
    </Panel>
  );
}

async function Workload() {
  const [all, people] = await Promise.all([cases(), users()]);
  const counts = new Map<string, number>();
  for (const c of all) {
    if (c.state !== "open" && c.state !== "needs_follow_up") continue;
    for (const a of c.assignees) counts.set(a, (counts.get(a) ?? 0) + 1);
  }
  const names = new Map(people.map((u) => [u.user_id, u.display_name]));
  const rows = [...counts.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
  if (rows.length === 0) return <p className="text-sm text-muted-foreground">No open cases are assigned.</p>;
  const max = rows[0][1];
  return (
    <ul className="space-y-2 text-sm">
      {rows.map(([id, n]) => (
        <li key={id}>
          <div className="flex justify-between">
            <span className="truncate">{names.get(id) ?? id}</span>
            <span className="tabular-nums font-medium">{n}</span>
          </div>
          <div className="mt-1 h-1.5 rounded-full bg-muted">
            <div className="h-full rounded-full bg-chart-1" style={{ width: `${(n / max) * 100}%` }} />
          </div>
        </li>
      ))}
    </ul>
  );
}
export function WorkloadPanel() {
  return (
    <Panel title="Team workload" subtitle="Open cases per auditor" skeletonClassName="h-32">
      <Workload />
    </Panel>
  );
}

/** "You have N high-score cases ..." The line is dropped if either source is unavailable. */
export async function Summary() {
  const data = await Promise.all([cases(), stats()]).catch(() => null);
  if (!data) return null;
  const [all, s] = data;
  const high = all.filter((c) => (c.state === "open" || c.state === "needs_follow_up") && c.score >= 0.9).length;
  const refs = s.totals.awaiting_referral;
  return (
    <p className="text-sm text-muted-foreground">
      You have <b className="text-foreground">{high} high-score {high === 1 ? "case" : "cases"}</b> waiting and{" "}
      <b className="text-foreground">{refs} {refs === 1 ? "referral" : "referrals"}</b> awaiting a supervisor.
    </p>
  );
}
