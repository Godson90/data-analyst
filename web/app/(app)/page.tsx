import { Suspense } from "react";
import { connection } from "next/server";
import { FlagBanner } from "@/components/flag-banner";
import {
  AttentionPanel,
  HeatmapPanel,
  KpiRow,
  StatePanel,
  Summary,
  VendorsPanel,
  WorkloadPanel,
} from "@/components/dashboard/panels";
import { getMe, type Me } from "@/lib/api";
import { greeting } from "@/lib/charts";

export default async function DashboardPage() {
  await connection(); // request-time only; never prerender at build
  let me: Me | null = null;
  try {
    me = await getMe();
  } catch {
    // greeting falls back to a generic welcome
  }
  const first = me?.display_name.split(" ")[0];
  const supervisor = me?.roles.includes("supervisor") ?? false;
  return (
    <main className="mx-auto w-full max-w-6xl space-y-4 p-4">
      <div>
        <h1 className="text-lg font-semibold">
          {first ? `${greeting(new Date())}, ${first}` : "Welcome"}
        </h1>
        <Suspense fallback={<p className="text-sm text-muted-foreground">Loading your summary…</p>}>
          <Summary />
        </Suspense>
      </div>
      <FlagBanner />
      <KpiRow />
      <div className="grid gap-3 lg:grid-cols-3">
        <StatePanel />
        <VendorsPanel />
        <HeatmapPanel />
      </div>
      <div className={supervisor ? "grid gap-3 lg:grid-cols-3" : undefined}>
        <div className={supervisor ? "lg:col-span-2" : undefined}>
          <AttentionPanel />
        </div>
        {supervisor && <WorkloadPanel />}
      </div>
    </main>
  );
}
