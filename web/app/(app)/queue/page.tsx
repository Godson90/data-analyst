import { Suspense } from "react";
import { connection } from "next/server";
import { FlagBanner } from "@/components/flag-banner";
import { Forbidden } from "@/components/forbidden";
import { Notice } from "@/components/notice";
import { CaseTable } from "@/components/queue/case-table";
import { loadCases } from "@/components/queue/load";
import { getMe } from "@/lib/api";

export default async function QueuePage() {
  await connection(); // request-time only; never prerender at build
  const me = await getMe();
  if (!me.roles.includes("auditor") && !me.roles.includes("supervisor")) return <Forbidden what="a work queue" />;
  const res = await loadCases();
  if (!res.ok && res.forbidden) return <Forbidden what="cases" />;
  return (
    <main className="mx-auto w-full max-w-6xl space-y-4 p-4">
      <div>
        <h1 className="text-lg font-semibold">My queue</h1>
        <p className="text-sm text-muted-foreground">Cases assigned to you. J and K move, Enter opens.</p>
      </div>
      <FlagBanner />
      {res.ok ? (
        <Suspense>
          <CaseTable cases={res.cases.filter((c) => c.assignees.includes(me.user_id))} />
        </Suspense>
      ) : (
        <Notice title={res.title}>{res.body}</Notice>
      )}
    </main>
  );
}
