import { Suspense } from "react";
import Link from "next/link";
import { connection } from "next/server";
import { FlagBanner } from "@/components/flag-banner";
import { Forbidden } from "@/components/forbidden";
import { Notice } from "@/components/notice";
import { CaseTable } from "@/components/queue/case-table";
import { loadCases, loadUserNames } from "@/components/queue/load";
import { getMe } from "@/lib/api";
import { cn } from "@/lib/utils";

const TABS = [
  { id: "awaiting", label: "Awaiting approval", state: "confirmed" },
  { id: "second", label: "Awaiting second sign-off", state: "referral_pending_second" },
  { id: "approved", label: "Approved", state: "referral_approved" },
] as const;

export default async function ReferralsPage({ searchParams }: PageProps<"/referrals">) {
  await connection();
  const sp = await searchParams;
  const tab = TABS.find((t) => t.id === sp.tab) ?? TABS[0];
  const me = await getMe().catch(() => null);
  // Referrals are for supervisors and oversight; the API enforces access, this is the polite page.
  if (me && !me.roles.some((r) => r === "supervisor" || r === "oversight" || r === "qa")) return <Forbidden what="referrals" />;
  const [res, names] = await Promise.all([loadCases(), loadUserNames()]);
  if (!res.ok && res.forbidden) return <Forbidden what="referrals" />;
  const counts = res.ok
    ? Object.fromEntries(TABS.map((t) => [t.id, res.cases.filter((c) => c.state === t.state).length]))
    : {};
  return (
    <main className="mx-auto w-full max-w-6xl space-y-4 p-4">
      <div>
        <h1 className="text-lg font-semibold">Referrals</h1>
        <p className="text-sm text-muted-foreground">Confirmed cases, referrals awaiting a second supervisor, and approved referrals.</p>
      </div>
      <FlagBanner />
      <nav aria-label="Referral status" className="flex gap-1 border-b">
        {TABS.map((t) => (
          <Link
            key={t.id}
            href={`/referrals?tab=${t.id}`}
            aria-current={t.id === tab.id ? "page" : undefined}
            className={cn(
              "-mb-px border-b-2 px-3 py-1.5 text-sm",
              t.id === tab.id ? "border-brand font-medium" : "border-transparent text-muted-foreground hover:text-foreground",
            )}
          >
            {t.label}
            {res.ok && <span className="ml-1.5 tabular-nums text-muted-foreground">{counts[t.id]}</span>}
          </Link>
        ))}
      </nav>
      {res.ok ? (
        <Suspense>
          <CaseTable key={tab.id} cases={res.cases.filter((c) => c.state === tab.state)} userNames={names} showAssignee />
        </Suspense>
      ) : (
        <Notice title={res.title}>{res.body}</Notice>
      )}
    </main>
  );
}
