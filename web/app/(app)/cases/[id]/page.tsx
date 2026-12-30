import Link from "next/link";
import { notFound } from "next/navigation";
import { connection } from "next/server";
import { CaseHeader } from "@/components/case/case-header";
import { DossierPanel } from "@/components/case/dossier-panel";
import { EvidenceTable, hasHighlights } from "@/components/case/evidence-table";
import { NotesPanel } from "@/components/case/notes-panel";
import { ReviewNotes } from "@/components/case/review-notes";
import { Timeline } from "@/components/case/timeline";
import { Panel } from "@/components/dashboard/panel";
import { FlagBanner } from "@/components/flag-banner";
import { Notice } from "@/components/notice";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { ApiError, getCase, getDossier, getEvidence, getMe, listUsers, type CaseDetail, type Me } from "@/lib/api";
import { canWorkCase, partiesRequired } from "@/lib/pending";

export default async function CasePage({ params }: PageProps<"/cases/[id]">) {
  await connection();
  const { id } = await params;

  let c: CaseDetail;
  let me: Me;
  try {
    [c, me] = await Promise.all([getCase(id), getMe()]);
  } catch (e) {
    if (e instanceof ApiError && e.status === 404) notFound();
    const signedOut = e instanceof ApiError && e.status === 401;
    return (
      <main className="mx-auto w-full max-w-4xl space-y-4 p-4">
        <Notice title={signedOut ? "Session expired" : "Case unavailable"}>
          {signedOut
            ? "Your session has expired; reload to sign in again."
            : "The case service could not be reached. Try again shortly."}
        </Notice>
        <Link className="underline underline-offset-2" href="/queue">
          Back to queue
        </Link>
      </main>
    );
  }

  // Each of these degrades on its own: names fall back to ids, evidence to its panel's error.
  const [users, evidence, dossier] = await Promise.all([
    listUsers().catch(() => []),
    getEvidence(id).catch(() => null),
    getDossier(id).catch(() => null),
  ]);
  const names = Object.fromEntries(users.map((u) => [u.user_id, u.display_name]));
  const payments = evidence?.payments.length ?? 0;
  const canWork = canWorkCase(me, c);
  const qa = me.roles.includes("qa");
  const supervisor = me.roles.includes("supervisor");
  const parties = partiesRequired(c.rule_id);
  const verifiers = [
    ...new Set(
      (dossier?.dossier?.sections ?? []).flatMap((s) => s.claims.flatMap((cl) => (cl.verifications ?? []).map((v) => v.verifier))),
    ),
  ];
  // A supervisor who approved the referral is no longer independent of its claims (the API answers 403).
  const approved = (c.referral_approvals ?? []).some((a) => a.approver === me.user_id);

  return (
    <main className="mx-auto flex w-full max-w-7xl flex-col gap-4 p-4 sm:block sm:space-y-4 md:p-6">
      <CaseHeader case={c} me={me} users={users} verifiers={verifiers} hasDossier={Boolean(dossier?.dossier)} />
      <FlagBanner />
      <div className="grid gap-4 lg:grid-cols-[minmax(0,1.7fr)_minmax(0,1fr)]">
        <div className="min-w-0 space-y-4">
          <Panel
            title={evidence ? `Evidence · ${payments} payment${payments === 1 ? "" : "s"}` : "Evidence"}
            subtitle={evidence && hasHighlights(evidence) ? "Matching fields highlighted" : undefined}
            error={evidence === null}
          >
            {evidence && <EvidenceTable evidence={evidence} />}
          </Panel>
          <DossierPanel
            caseId={c.case_id}
            canWork={canWork}
            canVerify={(canWork || qa) && !approved}
            names={names}
            partiesRequired={parties}
            initial={dossier}
          />
          <Card size="sm" className="min-w-0">
            <CardHeader>
              <CardTitle>Why this was flagged</CardTitle>
            </CardHeader>
            <CardContent>
              <p className="whitespace-pre-wrap break-words text-muted-foreground">{c.reason}</p>
            </CardContent>
          </Card>
        </div>
        <div className="min-w-0 space-y-4">
          <ReviewNotes
            caseId={c.case_id}
            notes={c.review_notes ?? []}
            names={names}
            userId={me.user_id}
            canWrite={supervisor || qa}
            canResolve={canWork}
            partiesRequired={parties}
          />
          <NotesPanel caseId={c.case_id} notes={c.notes} names={names} canWrite={canWork} />
          <Timeline case={c} names={names} />
        </div>
      </div>
    </main>
  );
}
