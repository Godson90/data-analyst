import Link from "next/link";
import { connection } from "next/server";
import { KindFilter, AUDIT_KINDS } from "@/components/audit/kind-filter";
import { Forbidden } from "@/components/forbidden";
import { Notice } from "@/components/notice";
import { loadUserNames } from "@/components/queue/load";
import { ApiError, getAudit, listCases, type AuditKind, type AuditPage } from "@/lib/api";
import { outcomeLabel } from "@/lib/audit";
import { shortIds, stateLabel } from "@/lib/format";
import { cn } from "@/lib/utils";

const CASE_ID_RE = /^[0-9a-f]{64}$/;
const PAGE_SIZE = 50;

export default async function AuditPage({ searchParams }: PageProps<"/audit">) {
  await connection();
  const sp = await searchParams;
  const raw = Array.isArray(sp.before) ? sp.before[0] : sp.before;
  const before = raw !== undefined && /^\d+$/.test(raw) ? Number(raw) : undefined;

  const rawKind = Array.isArray(sp.kind) ? sp.kind[0] : sp.kind;
  const kind: AuditKind = AUDIT_KINDS.find((k) => k.kind === rawKind)?.kind ?? "changes";

  let page: AuditPage;
  try {
    page = await getAudit(before, kind);
  } catch (e) {
    if (e instanceof ApiError && e.status === 403) return <Forbidden what="the audit log" />;
    const expired = e instanceof ApiError && e.status === 401;
    return (
      <main className="mx-auto w-full max-w-6xl space-y-4 p-4">
        <h1 className="text-lg font-semibold">Audit log</h1>
        <Notice title={expired ? "Session expired" : "Audit log unavailable"}>
          {expired
            ? "Your session has expired; reload to sign in again."
            : "The case service could not be reached. Try again shortly."}
        </Notice>
      </main>
    );
  }

  // Display names and short ids are best effort; the log still reads without them.
  const [names, cases] = await Promise.all([loadUserNames(), listCases().catch(() => [])]);
  const short = shortIds(cases.map((c) => c.case_id));
  const target = (t: string) => (CASE_ID_RE.test(t) ? (short.get(t) ?? `AUD-${t.slice(0, 6).toUpperCase()}`) : t);
  const last = page.records.at(-1);

  return (
    <main className="mx-auto w-full max-w-6xl space-y-4 p-4">
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="text-lg font-semibold">Audit log</h1>
        <span
          className={cn(
            "rounded-full px-2.5 py-0.5 text-xs font-medium",
            page.verified
              ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-400"
              : "bg-red-500/15 text-red-700 dark:text-red-400",
          )}
        >
          {page.verified ? "Chain verified ✓" : "Chain not verified ✗"}
        </span>
        {!page.verified && page.reason && <span className="text-xs text-muted-foreground">{page.reason}</span>}
      </div>
      <KindFilter value={kind} />
      <div className="overflow-x-auto rounded-lg border">
        <table className="w-full text-sm">
          <caption className="sr-only">Audit log, newest first</caption>
          <thead className="border-b text-left text-xs text-muted-foreground">
            <tr>
              <th scope="col" className="h-8 px-2 font-medium">Seq</th>
              <th scope="col" className="h-8 px-2 font-medium">Time</th>
              <th scope="col" className="h-8 px-2 font-medium">Actor</th>
              <th scope="col" className="h-8 px-2 font-medium">Action</th>
              <th scope="col" className="h-8 px-2 font-medium">Target</th>
              <th scope="col" className="h-8 px-2 font-medium">Outcome</th>
            </tr>
          </thead>
          <tbody>
            {page.records.length === 0 && (
              <tr>
                <td colSpan={6} className="px-2 py-8 text-center text-muted-foreground">No records of this kind yet.</td>
              </tr>
            )}
            {page.records.map((r) => (
              <tr key={r.seq} className="border-b last:border-0 hover:bg-muted/50">
                <td className="px-2 py-1.5 tabular-nums text-muted-foreground">{r.seq}</td>
                <td className="whitespace-nowrap px-2 py-1.5 tabular-nums">{new Date(r.ts).toLocaleString()}</td>
                <td className="px-2 py-1.5">{names[r.actor] ?? r.actor}</td>
                <td className="break-words px-2 py-1.5">{stateLabel(r.action)}</td>
                <td className="break-all px-2 py-1.5 tabular-nums">{target(r.target)}</td>
                <td className="px-2 py-1.5">
                  {(() => {
                    const o = outcomeLabel(r.detail);
                    return <span className={o.ok ? undefined : "text-amber-700 dark:text-amber-400"}>{o.text}</span>;
                  })()}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {last && page.records.length >= PAGE_SIZE && (
        <Link
          href={`/audit?kind=${kind}&before=${last.seq}`}
          className="inline-flex h-8 items-center rounded-lg border px-3 text-sm hover:bg-muted"
        >
          Load older
        </Link>
      )}
    </main>
  );
}
