import Link from "next/link";
import { connection } from "next/server";
import { FlagBanner } from "@/components/flag-banner";
import { cases, stats } from "@/components/dashboard/data";
import { HeatmapPanel, MonthlyPanel, RulesPanel, StatePanel, VendorsPanel } from "@/components/dashboard/panels";
import { Button } from "@/components/ui/button";
import type { Filters } from "@/lib/charts";

type Params = Record<string, string | string[] | undefined>;

const one = (v: string | string[] | undefined) => (Array.isArray(v) ? v[0] : v)?.trim() || undefined;
const FIELD = "h-8 rounded-lg border bg-background px-2 text-sm";

export default async function AnalyticsPage({ searchParams }: { searchParams: Promise<Params> }) {
  await connection(); // request-time only; never prerender at build
  const sp = await searchParams;
  const filters: Filters = { rule: one(sp.rule), agency: one(sp.agency), vendor: one(sp.vendor) };
  const active = Boolean(filters.rule || filters.agency || filters.vendor);

  // Option lists are best effort; the page works without them.
  const [s, all] = await Promise.all([stats().catch(() => null), cases().catch(() => null)]);
  const rules = [...new Set([...(s?.by_rule.map((r) => r.rule_id) ?? []), ...(all?.map((c) => c.rule_id) ?? [])])].sort();
  const agencies = [...new Set(s?.agency_rule.map((r) => r.agency) ?? [])].sort();
  const f = active ? filters : undefined;

  return (
    <main className="mx-auto w-full max-w-6xl space-y-4 p-4">
      <div>
        <h1 className="text-lg font-semibold">Analytics</h1>
        <p className="text-sm text-muted-foreground">Flagged exposure across rules, vendors and agencies.</p>
      </div>
      <FlagBanner />
      <form method="get" action="/analytics" className="flex flex-wrap items-end gap-3" aria-label="Filters">
        <label className="space-y-1 text-xs text-muted-foreground">
          Rule
          <select name="rule" defaultValue={filters.rule ?? ""} className={`${FIELD} block`}>
            <option value="">All rules</option>
            {rules.map((r) => <option key={r} value={r}>{r}</option>)}
          </select>
        </label>
        <label className="space-y-1 text-xs text-muted-foreground">
          Agency
          <select name="agency" defaultValue={filters.agency ?? ""} className={`${FIELD} block`}>
            <option value="">All agencies</option>
            {agencies.map((a) => <option key={a} value={a}>{a}</option>)}
          </select>
        </label>
        <label className="space-y-1 text-xs text-muted-foreground">
          Vendor
          <input name="vendor" defaultValue={filters.vendor ?? ""} placeholder="Vendor ID" maxLength={64} className={`${FIELD} block w-36`} />
        </label>
        <Button type="submit" size="sm">Apply</Button>
        {active && <Link href="/analytics" className="pb-1.5 text-sm underline underline-offset-2">Clear</Link>}
      </form>
      {active && (
        <p className="text-xs text-muted-foreground">
          Rule and vendor narrow the case-based charts. Agency narrows the heatmap only. Monthly exposure always shows all flagged cases.
        </p>
      )}
      <div className="grid gap-3 lg:grid-cols-2">
        <StatePanel filters={f} />
        <RulesPanel filters={f} />
        <VendorsPanel filters={f} limit={10} />
        <HeatmapPanel filters={f} />
      </div>
      <MonthlyPanel subtitle={active ? "By payment month; filters do not apply" : "By payment month"} />
      <section aria-labelledby="how" className="rounded-lg border p-3 text-xs text-muted-foreground">
        <h2 id="how" className="mb-1 font-medium text-foreground">How it&apos;s computed</h2>
        <ul className="list-disc space-y-0.5 pl-4">
          <li>Flagged exposure sums the amount at risk of every case except those marked not an exception, by rule, vendor, agency and payment month. Findings may overlap across rules, so these totals are not additive.</li>
          <li>Amount at risk counts only open and follow-up cases.</li>
          <li>Confirm rate is confirmed plus referral-approved cases, divided by all decided cases.</li>
          <li>Flags are potential exceptions that require verification; they are not findings of wrongdoing.</li>
        </ul>
      </section>
    </main>
  );
}
