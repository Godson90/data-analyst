"use client";

import { useEffect, useId, useRef, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import type { CaseDetail, CaseState, Me, UserInfo } from "@/lib/api";
import { canWorkCase, partiesRequired, type PendingAction } from "@/lib/pending";
import { isTyping } from "@/lib/use-list-keys";
import { DismissDialog } from "./dismiss-dialog";
import { ReassignMenu } from "./reassign-menu";

export const REFERRAL_BLOCKED = "You confirmed this case; another supervisor must approve the referral";
export const REFERRAL_FIRST_SIGNED = "You gave the first sign-off; a second supervisor must approve the referral";
export const REFERRAL_VERIFIED = "You verified claims on this case; another supervisor must approve the referral";
export const REFERRAL_NOTES_OPEN = "Every review note must be resolved before the referral can be approved";
export const AWAITING_SECOND = "Awaiting second sign-off";
const EXPORT_FAILED = "The workpaper export could not be downloaded.";

/** Mirrors api/cases.py DISPOSITION_TRANSITIONS. */
const TRANSITIONS: Partial<Record<CaseState, CaseState[]>> = {
  open: ["confirmed", "not_an_exception", "needs_follow_up"],
  needs_follow_up: ["confirmed", "not_an_exception"],
};

export const CONFIRM_REQUIRED = "A reason is required to confirm a potential exception";
export const FOLLOW_UP_REQUIRED = "A reason is required to mark a case for follow-up";

/** The auditor types the reason; it goes on the audit record. */
const confirmAction = (reason: string): PendingAction => ({
  kind: "disposition",
  state: "confirmed",
  reason,
  label: "Confirmed",
});
const followUpAction = (reason: string): PendingAction => ({
  kind: "disposition",
  state: "needs_follow_up",
  reason,
  label: "Marked for follow-up",
});

/** Touch targets: at least 44px tall below sm. */
const TOUCH = "max-sm:min-h-11 max-sm:flex-1";

function Kbd({ children }: { children: string }) {
  return (
    <kbd aria-hidden className="ml-0.5 font-sans text-xs opacity-60">
      {children}
    </kbd>
  );
}

/** Why `me` may not approve this referral (mirrors api/cases.py approve_referral), or null. */
function referralBlock(c: CaseDetail, me: Me, verifiers: string[]): string | null {
  if ((c.referral_approvals ?? []).some((a) => a.approver === me.user_id)) return REFERRAL_FIRST_SIGNED;
  const confirmedIt =
    c.confirmed_by === me.user_id || c.history.some((h) => h.to_state === "confirmed" && h.actor === me.user_id);
  if (confirmedIt) return REFERRAL_BLOCKED;
  if (verifiers.includes(me.user_id)) return REFERRAL_VERIFIED;
  if ((c.review_notes ?? []).some((n) => n.resolution === null)) return REFERRAL_NOTES_OPEN;
  return null;
}

const FILENAME_RE = /filename="([A-Za-z0-9._-]+\.(?:zip|pdf))"/;

/**
 * Download the case export through the same-origin route (the API token stays server-side): the
 * workpaper PDF, or the evidence bundle zip with the manifest, hashes and audit excerpt.
 */
async function downloadExport(caseId: string, format: "pdf" | "zip") {
  let res: Response;
  try {
    const query = format === "pdf" ? "?format=pdf" : "";
    res = await fetch(`/api/cases/${encodeURIComponent(caseId)}/export${query}`, { cache: "no-store" });
  } catch {
    toast.error(EXPORT_FAILED);
    return;
  }
  if (!res.ok) {
    const body: unknown = await res.json().catch(() => null);
    const detail = typeof body === "object" && body !== null && "detail" in body ? (body as { detail: unknown }).detail : null;
    toast.error(typeof detail === "string" ? detail : EXPORT_FAILED);
    return;
  }
  const name = FILENAME_RE.exec(res.headers.get("Content-Disposition") ?? "")?.[1] ?? `case-export.${format}`;
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  URL.revokeObjectURL(url);
}

/**
 * The case's actions, showing only what the caller can do from the current state.
 * C, D and F trigger Confirm, Not an exception and Follow-up when those are shown.
 */
export function ActionBar({
  case: c,
  me,
  users,
  verifiers = [],
  hasDossier = false,
  onAction,
}: {
  case: CaseDetail;
  me: Me;
  users: UserInfo[];
  /** Users who verified a claim on the case's dossier; they may not approve its referral. */
  verifiers?: string[];
  /** Whether the case has a dossier to export. */
  hasDossier?: boolean;
  onAction: (action: PendingAction) => void;
}) {
  const [dismissing, setDismissing] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [followingUp, setFollowingUp] = useState(false);
  const [referring, setReferring] = useState(false);
  const [exporting, setExporting] = useState(false);
  const blockedId = useId();
  const awaitingId = useId();
  const parties = partiesRequired(c.rule_id);

  const canWork = canWorkCase(me, c);
  const allowed = canWork ? (TRANSITIONS[c.state] ?? []) : [];
  const canConfirm = allowed.includes("confirmed");
  const canDismiss = allowed.includes("not_an_exception");
  const canFollowUp = allowed.includes("needs_follow_up");
  const supervisor = me.roles.includes("supervisor");
  const awaitingSecond = c.state === "referral_pending_second";
  const canRefer = supervisor && (c.state === "confirmed" || awaitingSecond);
  const blockReason = canRefer ? referralBlock(c, me, verifiers) : null;
  const referralBlocked = blockReason !== null;
  const firstApprover = (c.referral_approvals ?? [])[0]?.approver;
  const names = new Map(users.map((u) => [u.user_id, u.display_name]));
  const canExport =
    hasDossier && (supervisor || me.roles.includes("qa") || (me.roles.includes("auditor") && c.assignees.includes(me.user_id)));

  const dialogOpen = dismissing || referring || confirming || followingUp;
  const keys = useRef({ canConfirm, canDismiss, canFollowUp, dialogOpen });
  useEffect(() => {
    keys.current = { canConfirm, canDismiss, canFollowUp, dialogOpen };
  });

  useEffect(() => {
    function onKeyDown(e: KeyboardEvent) {
      const k = keys.current;
      if (e.metaKey || e.ctrlKey || e.altKey || e.repeat || k.dialogOpen || isTyping(e.target)) return;
      // Not while a menu (e.g. Reassign) or a dialog (e.g. the "?" help) has the keys. The dismiss
      // dialog is covered by `dismissing` above and keeps its own typing.
      if (e.target instanceof Element && e.target.closest('[role="menu"], [role="dialog"], [role="alertdialog"]')) return;
      const pressed = e.key.toLowerCase();
      // Each opens its reason box; preventDefault keeps the letter out of the box that opens.
      if (pressed === "c" && k.canConfirm) {
        e.preventDefault();
        setConfirming(true);
      } else if (pressed === "f" && k.canFollowUp) {
        e.preventDefault();
        setFollowingUp(true);
      } else if (pressed === "d" && k.canDismiss) {
        e.preventDefault();
        setDismissing(true);
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  if (!canWork && !supervisor && !canExport) return null;
  const act = (a: PendingAction) => onAction({ ...a, partiesRequired: parties });

  return (
    // Pinned to the bottom of the viewport below sm (last in <main>'s column); inline from sm up.
    <div className="sticky bottom-0 z-20 order-last -mx-4 flex flex-wrap items-center gap-2 border-t bg-background px-4 py-2 sm:static sm:order-none sm:mx-0 sm:border-0 sm:bg-transparent sm:p-0">
      {supervisor && (
        <ReassignMenu
          users={users}
          assignees={c.assignees}
          onReassign={(u) => onAction({ kind: "reassign", assignee: u.user_id, label: `Reassigned to ${u.display_name}` })}
        />
      )}
      {canFollowUp && (
        <Button variant="outline" className={TOUCH} onClick={() => setFollowingUp(true)} aria-keyshortcuts="F">
          Follow-up <Kbd>F</Kbd>
        </Button>
      )}
      {canDismiss && (
        <Button variant="outline" className={TOUCH} onClick={() => setDismissing(true)} aria-keyshortcuts="D">
          Not an exception <Kbd>D</Kbd>
        </Button>
      )}
      {canConfirm && (
        <Button className={TOUCH} onClick={() => setConfirming(true)} aria-keyshortcuts="C">
          Confirm <Kbd>C</Kbd>
        </Button>
      )}
      {canExport && (
        <>
          <Button
            variant="outline"
            className={TOUCH}
            disabled={exporting}
            onClick={async () => {
              setExporting(true);
              try {
                await downloadExport(c.case_id, "pdf");
              } finally {
                setExporting(false);
              }
            }}
          >
            Export workpaper (PDF)
          </Button>
          <Button
            variant="ghost"
            className={TOUCH}
            disabled={exporting}
            onClick={async () => {
              setExporting(true);
              try {
                await downloadExport(c.case_id, "zip");
              } finally {
                setExporting(false);
              }
            }}
          >
            Evidence bundle (.zip)
          </Button>
        </>
      )}
      {canRefer && (
        <span className="inline-flex flex-wrap items-center gap-2 max-sm:flex-1">
          {awaitingSecond && (
            <span id={awaitingId} className="text-xs font-medium text-muted-foreground">
              <span>{AWAITING_SECOND}</span>
              {firstApprover && <span> · first by {names.get(firstApprover) ?? firstApprover}</span>}
            </span>
          )}
          {referralBlocked ? (
            <Tooltip>
              {/* A disabled button gets no pointer events, so the wrapper carries the tooltip. */}
              <TooltipTrigger render={<span tabIndex={0} className="inline-flex rounded-lg" />}>
                <Button disabled className={TOUCH} aria-describedby={blockedId}>
                  Approve referral
                </Button>
              </TooltipTrigger>
              <TooltipContent>{blockReason}</TooltipContent>
              <span id={blockedId} className="sr-only">
                {blockReason}
              </span>
            </Tooltip>
          ) : (
            <Button
              className={TOUCH}
              aria-describedby={awaitingSecond ? awaitingId : undefined}
              onClick={() => setReferring(true)}
            >
              Approve referral
            </Button>
          )}
        </span>
      )}
      {canRefer && !referralBlocked && (
        <DismissDialog
          open={referring}
          onOpenChange={setReferring}
          title="Approve referral"
          description={
            awaitingSecond
              ? "Record the basis for your second sign-off. This approves the referral."
              : "Record the basis for approving this referral. A second supervisor must also sign off."
          }
          required="A reason is required to approve a referral"
          onSubmit={(reason) =>
            act({
              kind: "referral",
              reason,
              label: awaitingSecond ? "Referral approved" : "Referral approved (first sign-off)",
            })
          }
        />
      )}
      {canConfirm && (
        <DismissDialog
          open={confirming}
          onOpenChange={setConfirming}
          title="Confirm potential exception"
          description="Record the basis for confirming this flag. The reason goes on the audit record."
          required={CONFIRM_REQUIRED}
          onSubmit={(reason) => act(confirmAction(reason))}
        />
      )}
      {canFollowUp && (
        <DismissDialog
          open={followingUp}
          onOpenChange={setFollowingUp}
          title="Mark for follow-up"
          description="Record what still needs to be checked. The reason goes on the audit record."
          required={FOLLOW_UP_REQUIRED}
          onSubmit={(reason) => act(followUpAction(reason))}
        />
      )}
      {canDismiss && (
        <DismissDialog
          open={dismissing}
          onOpenChange={setDismissing}
          onSubmit={(reason) =>
            act({ kind: "disposition", state: "not_an_exception", reason, label: "Marked not an exception" })
          }
        />
      )}
    </div>
  );
}
