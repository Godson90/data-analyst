"use client";

import { useId, useState, useTransition } from "react";
import { toast } from "sonner";
import { addReviewNote, resolveReviewNote } from "@/app/actions";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Textarea } from "@/components/ui/textarea";
import type { ReviewNote } from "@/lib/api";
import { timeAgo } from "@/lib/format";
import { REASON_MAX } from "./dismiss-dialog";
import { useIndependence } from "./independence-dialog";

function ResolveForm({
  onSave,
  onCancel,
  saving,
}: {
  onSave: (resolution: string) => void;
  onCancel: () => void;
  saving: boolean;
}) {
  const [text, setText] = useState("");
  const id = useId();
  return (
    <form
      className="mt-1.5 space-y-1.5"
      onSubmit={(e) => {
        e.preventDefault();
        if (text.trim()) onSave(text.trim());
      }}
    >
      <label htmlFor={id} className="sr-only">
        Resolution
      </label>
      <Textarea
        id={id}
        value={text}
        maxLength={REASON_MAX}
        rows={2}
        autoFocus
        disabled={saving}
        placeholder="How was this addressed?"
        onChange={(e) => setText(e.target.value)}
        className="max-h-32 break-words"
      />
      <div className="flex gap-1">
        <Button type="submit" size="xs" disabled={saving || text.trim() === ""}>
          Save resolution
        </Button>
        <Button type="button" size="xs" variant="ghost" disabled={saving} onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

/**
 * Supervisory review notes. Supervisors and QA write them; a case worker other than the author
 * resolves them, and every note must be resolved before the referral can be approved.
 */
export function ReviewNotes({
  caseId,
  notes,
  names,
  userId,
  canWrite,
  canResolve,
  partiesRequired,
}: {
  caseId: string;
  notes: ReviewNote[];
  /** user id to display name */
  names: Record<string, string>;
  userId: string;
  canWrite: boolean;
  canResolve: boolean;
  partiesRequired?: boolean;
}) {
  const [text, setText] = useState("");
  const [resolving, setResolving] = useState<number | null>(null);
  const [saving, startSaving] = useTransition();
  const withIndependence = useIndependence();
  const name = (id: string) => names[id] ?? id;
  const open = notes.filter((n) => n.resolution === null).length;

  function add() {
    const body = text.trim();
    if (!body) return;
    startSaving(async () => {
      const result = await addReviewNote(caseId, body);
      if (result.ok) setText("");
      else toast.error(result.message);
    });
  }

  function resolve(noteId: number, resolution: string) {
    startSaving(async () => {
      const result = await withIndependence(caseId, () => resolveReviewNote(caseId, noteId, resolution), {
        partiesRequired,
      });
      if (result.ok) {
        setResolving(null);
        toast.success("Review note resolved");
      } else {
        toast.error(result.message);
      }
    });
  }

  return (
    <Card size="sm" className="min-w-0">
      <CardHeader className="flex flex-row items-center justify-between gap-2">
        <CardTitle>Review notes</CardTitle>
        {open > 0 && <Badge variant="secondary">{`${open} open`}</Badge>}
      </CardHeader>
      <CardContent className="space-y-3">
        {canWrite && (
          <form
            className="space-y-2"
            onSubmit={(e) => {
              e.preventDefault();
              add();
            }}
          >
            <Textarea
              aria-label="New review note"
              placeholder="Raise a point for the case worker to resolve"
              value={text}
              maxLength={REASON_MAX}
              rows={2}
              disabled={saving}
              onChange={(e) => setText(e.target.value)}
              className="max-h-48 break-words"
            />
            <div className="flex justify-end">
              <Button type="submit" size="sm" disabled={saving || text.trim() === ""}>
                Add review note
              </Button>
            </div>
          </form>
        )}
        {notes.length === 0 ? (
          <p className="text-sm text-muted-foreground">No review notes.</p>
        ) : (
          <ul className="space-y-3">
            {notes.map((n) => (
              <li key={n.id} className="text-sm">
                <p className="flex flex-wrap items-center gap-1.5 text-muted-foreground">
                  <span className="font-medium text-foreground">{name(n.author)}</span>·
                  <time dateTime={n.created_at}>{timeAgo(n.created_at)}</time>
                  <Badge variant={n.resolution === null ? "secondary" : "outline"}>
                    {n.resolution === null ? "Open" : "Resolved"}
                  </Badge>
                </p>
                <p className="mt-0.5 whitespace-pre-wrap break-words">{n.body}</p>
                {n.resolution !== null && (
                  <p className="mt-1 border-l-2 pl-2 text-muted-foreground">
                    <span className="font-medium">Resolved by {name(n.resolved_by ?? "")}</span>:{" "}
                    <span className="whitespace-pre-wrap break-words">{n.resolution}</span>
                  </p>
                )}
                {n.resolution === null && canResolve && n.author !== userId && (
                  resolving === n.id ? (
                    <ResolveForm saving={saving} onCancel={() => setResolving(null)} onSave={(r) => resolve(n.id, r)} />
                  ) : (
                    <Button type="button" size="xs" variant="outline" className="mt-1" onClick={() => setResolving(n.id)}>
                      Resolve
                    </Button>
                  )
                )}
              </li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}
