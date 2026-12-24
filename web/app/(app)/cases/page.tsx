import { Suspense } from "react";
import { connection } from "next/server";
import { FlagBanner } from "@/components/flag-banner";
import { Forbidden } from "@/components/forbidden";
import { Notice } from "@/components/notice";
import { CaseTable } from "@/components/queue/case-table";
import { loadCases, loadUserNames } from "@/components/queue/load";
import { getMe } from "@/lib/api";

export default async function AllCasesPage() {
  await connection();
  const me = await getMe();
  if (!me.roles.includes("supervisor") && !me.roles.includes("oversight")) return <Forbidden what="all cases" />;
  const [res, names] = await Promise.all([loadCases(), loadUserNames()]);
  if (!res.ok && res.forbidden) return <Forbidden what="all cases" />;
  return (
    <main className="mx-auto w-full max-w-6xl space-y-4 p-4">
      <div>
        <h1 className="text-lg font-semibold">All cases</h1>
        <p className="text-sm text-muted-foreground">Every case you can see, across assignees.</p>
      </div>
      <FlagBanner />
      {res.ok ? (
        <Suspense>
          <CaseTable cases={res.cases} userNames={names} showAssignee />
        </Suspense>
      ) : (
        <Notice title={res.title}>{res.body}</Notice>
      )}
    </main>
  );
}
