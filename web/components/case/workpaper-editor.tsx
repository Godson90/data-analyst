"use client";

import { useEffect, useId, useState, useTransition } from "react";
import { toast } from "sonner";
import { saveWorkpaper } from "@/app/actions";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import type { WorkpaperView } from "@/lib/api";
import { timeAgo } from "@/lib/format";
import { cn } from "@/lib/utils";
import { useIndependence } from "./independence-dialog";

export const AI_DRAFT_LABEL = "AI-drafted, verify before relying";
/** Mirrors api/review.py WORKPAPER_MAX. */
export const WORKPAPER_MAX = 100_000;

const PRE = "max-h-96 overflow-auto rounded-md border bg-muted/40 p-3 font-mono text-xs whitespace-pre-wrap break-words";

function AiDraftBadge() {
  return (
    <span className="rounded-sm border border-amber-300 bg-amber-50 px-1.5 py-0.5 text-xs font-medium text-amber-900 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-200">
      {AI_DRAFT_LABEL}
    </span>
  );
}

function DiffView({ diff }: { diff: string }) {
  if (!diff) return <p className="text-sm text-muted-foreground">No changes from the AI draft.</p>;
  const lines = diff.replace(/\n$/, "").split("\n");
  return (
    <pre className={PRE} aria-label="Changes from the AI draft">
      {lines.map((line, i) => {
        // The two file headers come first; a removed "---" rule later in the text is still a removal.
        const header = (i < 2 && /^(---|\+\+\+) /.test(line)) || line.startsWith("@@");
        return (
          <span
            key={i}
            className={cn(
              "block",
              header
                ? "text-muted-foreground"
                : line.startsWith("+")
                  ? "bg-emerald-50 text-emerald-900 dark:bg-emerald-950 dark:text-emerald-200"
                  : line.startsWith("-")
                    ? "bg-red-50 text-destructive dark:bg-red-950"
                    : undefined,
            )}
          >
            {line}
          </span>
        );
      })}
    </pre>
  );
}

/**
 * The workpaper for the case's latest dossier: the AI draft (read-only, labelled), the auditor's
 * editor, the saved versions and a diff of the current text against the draft.
 */
export function WorkpaperEditor({
  caseId,
  canEdit,
  names,
  partiesRequired,
  initial,
}: {
  caseId: string;
  canEdit: boolean;
  /** user id to display name */
  names: Record<string, string>;
  partiesRequired?: boolean;
  initial?: WorkpaperView;
}) {
  const [view, setView] = useState<WorkpaperView | null>(initial ?? null);
  const [text, setText] = useState(initial?.current ?? "");
  const [failed, setFailed] = useState(false);
  const [saving, startSaving] = useTransition();
  const withIndependence = useIndependence();
  const editorId = useId();
  const draftId = useId();
  const currentId = useId();

  useEffect(() => {
    if (initial) return;
    let stopped = false;
    fetch(`/api/cases/${encodeURIComponent(caseId)}/dossier/workpaper`, { cache: "no-store" })
      .then(async (res) => {
        if (!res.ok) throw new Error(String(res.status));
        const loaded = (await res.json()) as WorkpaperView;
        if (stopped) return;
        setView(loaded);
        setText(loaded.current);
      })
      .catch(() => !stopped && setFailed(true));
    return () => {
      stopped = true;
    };
  }, [caseId, initial]);

  if (!view) {
    return failed ? (
      <p role="alert" className="text-sm text-destructive">
        The workpaper could not be loaded.
      </p>
    ) : (
      <p role="status" className="text-sm text-muted-foreground">
        Loading the workpaper…
      </p>
    );
  }

  const changed = text !== view.current && text.trim() !== "";
  // Until someone saves a version, the current workpaper is the AI draft and is labelled as such.
  // The label sits beside the text, never inside it.
  const stillDraft = view.versions.length === 0;

  function save() {
    if (!changed) return;
    startSaving(async () => {
      const result = await withIndependence(caseId, () => saveWorkpaper(caseId, text), { partiesRequired });
      if (result.ok) {
        setView(result.view);
        setText(result.view.current);
        toast.success("Workpaper saved");
      } else {
        toast.error(result.message);
      }
    });
  }

  return (
    <div className="space-y-4">
      <section aria-labelledby={draftId} className="space-y-1.5">
        <div className="flex flex-wrap items-center gap-2">
          <h3 id={draftId} className="text-sm font-semibold">
            AI draft
          </h3>
          <AiDraftBadge />
        </div>
        <pre className={PRE}>{view.ai_draft}</pre>
      </section>

      {canEdit ? (
        <form
          className="space-y-1.5"
          onSubmit={(e) => {
            e.preventDefault();
            save();
          }}
        >
          <div className="flex flex-wrap items-center gap-2">
            <label htmlFor={editorId} className="text-sm font-semibold">
              Your workpaper
            </label>
            {stillDraft && <AiDraftBadge />}
          </div>
          <Textarea
            id={editorId}
            value={text}
            maxLength={WORKPAPER_MAX}
            rows={12}
            disabled={saving}
            onChange={(e) => setText(e.target.value)}
            className="max-h-[32rem] font-mono text-xs break-words"
          />
          <div className="flex items-center justify-between gap-2">
            <p className="text-xs text-muted-foreground tabular-nums">
              {text.length.toLocaleString()} / {WORKPAPER_MAX.toLocaleString()}
            </p>
            <Button type="submit" size="sm" disabled={!changed || saving}>
              Save version
            </Button>
          </div>
        </form>
      ) : (
        <section aria-labelledby={currentId} className="space-y-1.5">
          <div className="flex flex-wrap items-center gap-2">
            <h3 id={currentId} className="text-sm font-semibold">
              Current workpaper
            </h3>
            {stillDraft && <AiDraftBadge />}
          </div>
          <pre className={PRE}>{view.current}</pre>
        </section>
      )}

      <section className="space-y-1.5">
        <h3 className="text-sm font-semibold">Versions</h3>
        {view.versions.length === 0 ? (
          <p className="text-sm text-muted-foreground">No versions saved yet; the workpaper is the AI draft.</p>
        ) : (
          <ol className="space-y-1">
            {view.versions.map((v, i) => (
              <li key={v.id} className="text-sm">
                <details>
                  <summary className="cursor-pointer text-muted-foreground">
                    Version {view.versions.length - i} · {names[v.author] ?? v.author} ·{" "}
                    <time dateTime={v.created_at}>{timeAgo(v.created_at)}</time>
                  </summary>
                  <pre className={cn(PRE, "mt-1")}>{v.body_md}</pre>
                </details>
              </li>
            ))}
          </ol>
        )}
      </section>

      <section className="space-y-1.5">
        <h3 className="text-sm font-semibold">Changes from the AI draft</h3>
        <DiffView diff={view.diff} />
      </section>
    </div>
  );
}
