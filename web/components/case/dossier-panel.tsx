"use client";

import { useEffect, useState, useTransition } from "react";
import { toast } from "sonner";
import { requestDossier } from "@/app/actions";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import type { Citation, Claim, DossierState } from "@/lib/api";
import { cn } from "@/lib/utils";

export const DOSSIER_BANNER = "AI-drafted from the records below. Verify before relying on it.";
export const UNSUPPORTED_LABEL = "Not supported by the records";
const POLL_MS = 3000;

const CHIP =
  "inline-flex items-center rounded-sm border bg-muted px-1.5 py-0.5 text-xs text-foreground hover:bg-accent focus-visible:outline-2";

function chipLabel(c: Citation): string {
  return `${c.source_type.replace(/_/g, " ")} ${c.source_id}${c.page ? ` p.${c.page}` : ""}`;
}

/** Show the evidence-table row of a cited payment. A payment citation's source_id is
 *  `payment:<payment_id>` (mcp_servers/ledger.py); the row id is `payment-<payment_id>`. */
export function showPaymentRow(sourceId: string) {
  const row = document.getElementById(`payment-${sourceId.replace(/^payment:/, "")}`);
  if (!row) return;
  row.scrollIntoView({ block: "center" });
  row.setAttribute("data-cited", "true");
  window.setTimeout(() => row.removeAttribute("data-cited"), 3000);
}

function CitationChip({ caseId, citation }: { caseId: string; citation: Citation }) {
  const label = chipLabel(citation);
  if (citation.source_type === "document") {
    const href = `/api/cases/${encodeURIComponent(caseId)}/documents/${encodeURIComponent(citation.source_id)}${
      citation.page ? `#page=${citation.page}` : ""
    }`;
    return (
      <a className={CHIP} href={href} target="_blank" rel="noopener noreferrer" title={citation.quote ?? undefined}>
        {label}
      </a>
    );
  }
  if (citation.source_type === "payment") {
    return (
      <button
        type="button"
        className={CHIP}
        title={citation.quote ?? "Show this payment in the evidence table"}
        onClick={() => showPaymentRow(citation.source_id)}
      >
        {label}
      </button>
    );
  }
  return (
    <span className={CHIP} title={citation.quote ?? label} tabIndex={0}>
      {label}
    </span>
  );
}

function ClaimItem({ caseId, claim }: { caseId: string; claim: Claim }) {
  const unsupported = claim.status !== "supported";
  return (
    <li className={cn("space-y-1 text-sm", unsupported && "text-muted-foreground")}>
      <p className={cn("whitespace-pre-wrap break-words", claim.status === "removed" && "line-through")}>{claim.text}</p>
      {claim.status === "unsupported" && (
        <p className="text-xs">
          <span className="font-medium">{UNSUPPORTED_LABEL}</span>
          {claim.critic_note ? (
            <>
              {" · "}
              <span>{claim.critic_note}</span>
            </>
          ) : null}
        </p>
      )}
      {claim.status === "removed" && <p className="text-xs font-medium">Removed by the reviewer</p>}
      {claim.citations.length > 0 && (
        <div className="flex flex-wrap gap-1">
          {claim.citations.map((c, i) => (
            <CitationChip key={`${c.source_type}-${c.source_id}-${i}`} caseId={caseId} citation={c} />
          ))}
        </div>
      )}
    </li>
  );
}

function copyText(text: string) {
  navigator.clipboard.writeText(text).then(
    () => toast.success("Workpaper copied"),
    () => toast.error("Could not copy the workpaper"),
  );
}

function downloadText(text: string, filename: string) {
  const url = URL.createObjectURL(new Blob([text], { type: "text/markdown;charset=utf-8" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

/** The AI-drafted dossier for a case: citations checked server-side, unsupported claims muted. */
export function DossierPanel({
  caseId,
  canWork,
  initial,
}: {
  caseId: string;
  canWork: boolean;
  initial: DossierState | null;
}) {
  const [state, setState] = useState<DossierState>(initial ?? { run: null, dossier: null });
  const [showRemoved, setShowRemoved] = useState(false);
  const [requesting, startRequest] = useTransition();
  const status = state.run?.status;
  const active = status === "queued" || status === "running";

  useEffect(() => {
    if (!active) return;
    let stopped = false;
    const timer = setInterval(async () => {
      try {
        const res = await fetch(`/api/cases/${encodeURIComponent(caseId)}/dossier`, { cache: "no-store" });
        if (res.ok && !stopped) setState((await res.json()) as DossierState);
      } catch {
        // transient; the next tick retries
      }
    }, POLL_MS);
    return () => {
      stopped = true;
      clearInterval(timer);
    };
  }, [active, caseId]);

  function generate() {
    startRequest(async () => {
      const result = await requestDossier(caseId);
      if (!result.ok) {
        toast.error(result.message);
        return;
      }
      const now = new Date().toISOString();
      setState((s) => ({
        ...s,
        run: { run_id: "", status: "queued", current_step: null, error: null, created_at: now, updated_at: now },
      }));
    });
  }

  const { dossier, run } = state;
  const removedCount = dossier ? dossier.sections.reduce((n, s) => n + s.claims.filter((c) => c.status === "removed").length, 0) : 0;
  const busy = requesting || active;

  return (
    <Card size="sm" className="min-w-0">
      <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2">
        <CardTitle>Dossier</CardTitle>
        <div className="flex flex-wrap gap-2">
          {dossier && (
            <>
              <Button type="button" size="sm" variant="outline" onClick={() => copyText(dossier.workpaper_md)}>
                Copy workpaper
              </Button>
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => downloadText(dossier.workpaper_md, `dossier-${caseId}.md`)}
              >
                Download workpaper (.md)
              </Button>
            </>
          )}
          {canWork && !active && (
            <Button type="button" size="sm" disabled={busy} onClick={generate}>
              {dossier ? "Re-run" : run?.status === "failed" ? "Try again" : "Generate dossier"}
            </Button>
          )}
        </div>
      </CardHeader>
      <CardContent className="space-y-3">
        {active && (
          <p role="status" className="text-sm text-muted-foreground">
            {status === "queued" ? "Queued…" : `Running: ${run?.current_step ?? "starting"}`}
          </p>
        )}
        {status === "failed" && (
          <p role="alert" className="text-sm text-destructive">
            The dossier run failed{run?.error ? `: ${run.error}` : "."}
          </p>
        )}
        {!dossier && !run && <p className="text-sm text-muted-foreground">No dossier has been generated for this case.</p>}
        {dossier && (
          <>
            <p className="rounded-md border border-amber-300 bg-amber-50 px-3 py-2 text-sm font-medium text-amber-900 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-200">
              {DOSSIER_BANNER}
            </p>
            {removedCount > 0 && (
              <Button type="button" size="sm" variant="ghost" onClick={() => setShowRemoved((v) => !v)}>
                {showRemoved ? `Hide removed (${removedCount})` : `Show removed (${removedCount})`}
              </Button>
            )}
            {dossier.sections.map((section) => {
              const claims = section.claims.filter((c) => showRemoved || c.status !== "removed");
              return (
                <section key={section.name} className="space-y-2">
                  <h3 className="text-sm font-semibold">{section.name}</h3>
                  {section.placeholder && <p className="text-sm text-muted-foreground">{section.placeholder}</p>}
                  {claims.length > 0 && (
                    <ul className="space-y-2">
                      {claims.map((c) => (
                        <ClaimItem key={c.id} caseId={caseId} claim={c} />
                      ))}
                    </ul>
                  )}
                </section>
              );
            })}
          </>
        )}
      </CardContent>
    </Card>
  );
}
