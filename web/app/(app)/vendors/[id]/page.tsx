import { Suspense } from "react";
import Link from "next/link";
import { notFound } from "next/navigation";
import { connection } from "next/server";
import { FlagBanner } from "@/components/flag-banner";
import { Forbidden } from "@/components/forbidden";
import { Notice } from "@/components/notice";
import { CaseTable } from "@/components/queue/case-table";
import { loadCases, loadUserNames } from "@/components/queue/load";
import { getEvidence } from "@/lib/api";
import { centsToString, flaggedCases, toCents } from "@/lib/charts";
import { safeMoney } from "@/lib/format";

export default async function VendorPage({ params }: PageProps<"/vendors/[id]">) {
  await connection();
  const { id: rawId } = await params;
  let id = rawId;
  try {
    id = decodeURIComponent(rawId);
  } catch {
    // keep the raw segment; it will simply match nothing
  }
  const res = await loadCases();
  if (!res.ok && res.forbidden) return <Forbidden what="vendors" />;
  if (!res.ok) {
    return (
      <main className="mx-auto w-full max-w-6xl space-y-4 p-4">
        <Notice title={res.title}>{res.body}</Notice>
      </main>
    );
  }
  const cases = res.cases.filter((c) => c.entity_key === id);
  if (cases.length === 0) notFound();

  // The vendor name only appears in case evidence; one lookup is enough.
  let name: string | null = null;
  try {
    name = (await getEvidence(cases[0].case_id)).vendor?.name ?? null;
  } catch {
    // fall back to the vendor id
  }
  const flagged = flaggedCases(cases, {});
  const exposure = centsToString(flagged.reduce((sum, c) => sum + toCents(c.amount_at_risk), 0n));
  const names = await loadUserNames();

  return (
    <main className="mx-auto w-full max-w-6xl space-y-4 p-4">
      <div>
        <Link href="/vendors" className="text-xs text-muted-foreground underline underline-offset-2">
          All vendors
        </Link>
        <h1 className="mt-1 text-lg font-semibold">{name ?? id}</h1>
        <p className="text-sm text-muted-foreground">
          {name ? `${id} · ` : ""}
          {flagged.length} flagged {flagged.length === 1 ? "case" : "cases"} · {safeMoney(exposure)} flagged exposure
        </p>
      </div>
      <FlagBanner />
      <Suspense>
        <CaseTable cases={cases} userNames={names} showAssignee />
      </Suspense>
    </main>
  );
}
