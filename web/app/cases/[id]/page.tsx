import Link from "next/link";
import { notFound } from "next/navigation";
import { connection } from "next/server";
import { FlagBanner } from "@/components/flag-banner";
import { Notice } from "@/components/notice";
import { StateBadge } from "@/components/state-badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { ApiError, fetchCase, formatMoney, type CaseDetail } from "@/lib/cases";
import { apiConfig } from "@/lib/session";

export default async function CasePage({ params }: PageProps<"/cases/[id]">) {
  await connection();
  const { id } = await params;
  const cfg = apiConfig();
  const back = (
    <Link className="underline underline-offset-2" href="/">
      Back to queue
    </Link>
  );
  if (!cfg) {
    return (
      <main className="mx-auto w-full max-w-4xl space-y-4 p-4">
        <Notice title="Not signed in">No credentials are configured for this session.</Notice>
        {back}
      </main>
    );
  }

  let c: CaseDetail;
  try {
    c = await fetchCase(cfg.apiBase, cfg.token, id);
  } catch (e) {
    if (e instanceof ApiError && e.status === 404) notFound();
    const signedOut = e instanceof ApiError && e.status === 401;
    return (
      <main className="mx-auto w-full max-w-4xl space-y-4 p-4">
        <Notice title={signedOut ? "Not signed in" : "Case unavailable"}>
          {signedOut
            ? "Your session was not accepted. Sign in and try again."
            : "The case service could not be reached. Try again shortly."}
        </Notice>
        {back}
      </main>
    );
  }

  const rows: [string, React.ReactNode][] = [
    ["Rule", `${c.rule_id}${c.rule_version ? ` (v${c.rule_version})` : ""}`],
    ["Entity", c.entity_key],
    ["Amount at risk", formatMoney(c.amount_at_risk)],
    ["Score", String(c.score)],
    ["State", <StateBadge key="s" state={c.state} />],
    ["Evidence", c.evidence_ids?.length ? c.evidence_ids.join(", ") : "None"],
  ];

  return (
    <main className="mx-auto w-full max-w-4xl space-y-4 p-4">
      {back}
      <FlagBanner />
      <Card>
        <CardHeader>
          <CardTitle>Case {c.case_id}</CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          <dl className="grid grid-cols-[10rem_1fr] gap-x-4 gap-y-2 text-sm">
            {rows.map(([k, v]) => (
              <div key={k} className="contents">
                <dt className="font-medium text-muted-foreground">{k}</dt>
                <dd>{v}</dd>
              </div>
            ))}
          </dl>
          <section aria-labelledby="reason">
            <h2 id="reason" className="text-sm font-medium text-muted-foreground">Reason flagged</h2>
            <p className="text-sm whitespace-pre-wrap">{c.reason}</p>
          </section>
        </CardContent>
      </Card>
    </main>
  );
}
