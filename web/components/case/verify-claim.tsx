"use client";

import { useId, useState, useTransition } from "react";
import { toast } from "sonner";
import { verifyClaim } from "@/app/actions";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import type { Verdict, Verification } from "@/lib/api";
import { timeAgo } from "@/lib/format";
import { cn } from "@/lib/utils";
import { REASON_MAX } from "./dismiss-dialog";
import { useIndependence } from "./independence-dialog";

export const APPROVER_CANNOT_VERIFY =
  "You approved this referral, so you can no longer verify its claims.";

const VERDICTS: { value: Verdict; label: string }[] = [
  { value: "agree", label: "Agree" },
  { value: "disagree", label: "Disagree" },
  { value: "could_not_trace", label: "Could not trace" },
];
const VERDICT_LABEL = Object.fromEntries(VERDICTS.map((v) => [v.value, v.label])) as Record<Verdict, string>;

/** A dossier claim's verifications and, for a reviewer who may add one, the verdict controls. */
export function VerifyClaim({
  caseId,
  claimId,
  verifications,
  names,
  canVerify,
  partiesRequired,
  onVerified,
}: {
  caseId: string;
  claimId: string;
  verifications: Verification[];
  /** user id to display name */
  names: Record<string, string>;
  canVerify: boolean;
  partiesRequired?: boolean;
  onVerified?: () => void;
}) {
  const [verdict, setVerdict] = useState<Verdict | null>(null);
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [saving, startSaving] = useTransition();
  const withIndependence = useIndependence();
  const noteId = useId();
  const noteNeeded = verdict !== null && verdict !== "agree";
  const ready = verdict !== null && (!noteNeeded || note.trim() !== "");

  function save() {
    if (!ready || verdict === null) return;
    const body = note.trim();
    startSaving(async () => {
      setError(null);
      const result = await withIndependence(caseId, () => verifyClaim(caseId, claimId, verdict, body), {
        partiesRequired,
      });
      if (result.ok) {
        setVerdict(null);
        setNote("");
        toast.success("Verification recorded");
        onVerified?.();
      } else {
        setError(result.status === 403 ? APPROVER_CANNOT_VERIFY : result.message);
      }
    });
  }

  if (!canVerify && verifications.length === 0) return null;

  return (
    <div className="space-y-1.5 border-l-2 pl-2 text-xs">
      {verifications.length > 0 && (
        <ul aria-label="Verifications" className="space-y-0.5 text-muted-foreground">
          {verifications.map((v) => (
            <li key={`${v.verifier}-${v.created_at}`} className="break-words">
              <span className="font-medium text-foreground">{names[v.verifier] ?? v.verifier}</span>:{" "}
              <span className={cn("font-medium", v.verdict !== "agree" && "text-destructive")}>
                {VERDICT_LABEL[v.verdict] ?? "Unknown verdict"}
              </span>
              {v.note && <span> · {v.note}</span>} · <time dateTime={v.created_at}>{timeAgo(v.created_at)}</time>
            </li>
          ))}
        </ul>
      )}
      {canVerify && (
        <form
          className="space-y-1.5"
          onSubmit={(e) => {
            e.preventDefault();
            save();
          }}
        >
          <div role="group" aria-label="Verify this claim" className="flex flex-wrap gap-1">
            {VERDICTS.map((v) => (
              <Button
                key={v.value}
                type="button"
                size="xs"
                variant={verdict === v.value ? "default" : "outline"}
                aria-pressed={verdict === v.value}
                disabled={saving}
                onClick={() => setVerdict(v.value)}
              >
                {v.label}
              </Button>
            ))}
          </div>
          {verdict !== null && (
            <>
              <label htmlFor={noteId} className="sr-only">
                Verification note
              </label>
              <Textarea
                id={noteId}
                value={note}
                maxLength={REASON_MAX}
                rows={2}
                disabled={saving}
                placeholder={noteNeeded ? "What did you find? (required)" : "Note (optional)"}
                onChange={(e) => setNote(e.target.value)}
                className="max-h-32 break-words text-xs"
              />
              <div className="flex gap-1">
                <Button type="submit" size="xs" disabled={!ready || saving}>
                  Save verification
                </Button>
                <Button
                  type="button"
                  size="xs"
                  variant="ghost"
                  disabled={saving}
                  onClick={() => {
                    setVerdict(null);
                    setNote("");
                  }}
                >
                  Cancel
                </Button>
              </div>
            </>
          )}
          {error && (
            <p role="alert" className="text-destructive">
              {error}
            </p>
          )}
        </form>
      )}
    </div>
  );
}
