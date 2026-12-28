"use client";

import { useEffect, useId, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import type { CaseDetail, CaseState, Me, UserInfo } from "@/lib/api";
import { canWorkCase, type PendingAction } from "@/lib/pending";
import { isTyping } from "@/lib/use-list-keys";
import { DismissDialog } from "./dismiss-dialog";
import { ReassignMenu } from "./reassign-menu";

export const REFERRAL_BLOCKED = "You confirmed this case; another supervisor must approve the referral";

/** Mirrors api/cases.py DISPOSITION_TRANSITIONS. */
const TRANSITIONS: Partial<Record<CaseState, CaseState[]>> = {
  open: ["confirmed", "not_an_exception", "needs_follow_up"],
  needs_follow_up: ["confirmed", "not_an_exception"],
};

const CONFIRM: PendingAction = { kind: "disposition", state: "confirmed", reason: "Confirmed", label: "Confirmed" };
const FOLLOW_UP: PendingAction = {
  kind: "disposition",
  state: "needs_follow_up",
  reason: "Marked for follow-up",
  label: "Marked for follow-up",
};

/** Touch targets: at least 44px tall below sm. */
const TOUCH = "max-sm:min-h-11 max-sm:flex-1";

function Kbd({ children }: { children: string }) {
  return (
    <kbd aria-hidden className="ml-0.5 font-sans text-xs opacity-60">
      {children}
    </kbd>
  );
}

/**
 * The case's actions, showing only what the caller can do from the current state.
 * C, D and F trigger Confirm, Not an exception and Follow-up when those are shown.
 */
export function ActionBar({
  case: c,
  me,
  users,
  onAction,
}: {
  case: CaseDetail;
  me: Me;
  users: UserInfo[];
  onAction: (action: PendingAction) => void;
}) {
  const [dismissing, setDismissing] = useState(false);
  const [referring, setReferring] = useState(false);
  const blockedId = useId();

  const canWork = canWorkCase(me, c);
  const allowed = canWork ? (TRANSITIONS[c.state] ?? []) : [];
  const canConfirm = allowed.includes("confirmed");
  const canDismiss = allowed.includes("not_an_exception");
  const canFollowUp = allowed.includes("needs_follow_up");
  const supervisor = me.roles.includes("supervisor");
  const canRefer = supervisor && c.state === "confirmed";
  const referralBlocked = canRefer && me.user_id === c.confirmed_by;

  const keys = useRef({ canConfirm, canDismiss, canFollowUp, dismissing, referring, onAction });
  useEffect(() => {
    keys.current = { canConfirm, canDismiss, canFollowUp, dismissing, referring, onAction };
  });

  useEffect(() => {
    function onKeyDown(e: KeyboardEvent) {
      const k = keys.current;
      if (e.metaKey || e.ctrlKey || e.altKey || e.repeat || k.dismissing || k.referring || isTyping(e.target)) return;
      // Not while a menu (e.g. Reassign) or a dialog (e.g. the "?" help) has the keys. The dismiss
      // dialog is covered by `dismissing` above and keeps its own typing.
      if (e.target instanceof Element && e.target.closest('[role="menu"], [role="dialog"], [role="alertdialog"]')) return;
      const pressed = e.key.toLowerCase();
      if (pressed === "c" && k.canConfirm) k.onAction(CONFIRM);
      else if (pressed === "f" && k.canFollowUp) k.onAction(FOLLOW_UP);
      else if (pressed === "d" && k.canDismiss) {
        e.preventDefault(); // keep the "d" out of the reason box that opens
        setDismissing(true);
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  if (!canWork && !supervisor) return null;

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
        <Button variant="outline" className={TOUCH} onClick={() => onAction(FOLLOW_UP)} aria-keyshortcuts="F">
          Follow-up <Kbd>F</Kbd>
        </Button>
      )}
      {canDismiss && (
        <Button variant="outline" className={TOUCH} onClick={() => setDismissing(true)} aria-keyshortcuts="D">
          Not an exception <Kbd>D</Kbd>
        </Button>
      )}
      {canConfirm && (
        <Button className={TOUCH} onClick={() => onAction(CONFIRM)} aria-keyshortcuts="C">
          Confirm <Kbd>C</Kbd>
        </Button>
      )}
      {canRefer &&
        (referralBlocked ? (
          <Tooltip>
            {/* A disabled button gets no pointer events, so the wrapper carries the tooltip. */}
            <TooltipTrigger render={<span tabIndex={0} className="inline-flex rounded-lg" />}>
              <Button disabled className={TOUCH} aria-describedby={blockedId}>
                Approve referral
              </Button>
            </TooltipTrigger>
            <TooltipContent>{REFERRAL_BLOCKED}</TooltipContent>
            <span id={blockedId} className="sr-only">
              {REFERRAL_BLOCKED}
            </span>
          </Tooltip>
        ) : (
          <Button className={TOUCH} onClick={() => setReferring(true)}>Approve referral</Button>
        ))}
      {canRefer && !referralBlocked && (
        <DismissDialog
          open={referring}
          onOpenChange={setReferring}
          title="Approve referral"
          description="Record the basis for approving this referral."
          required="A reason is required to approve a referral"
          onSubmit={(reason) => onAction({ kind: "referral", reason, label: "Referral approved" })}
        />
      )}
      {canDismiss && (
        <DismissDialog
          open={dismissing}
          onOpenChange={setDismissing}
          onSubmit={(reason) =>
            onAction({ kind: "disposition", state: "not_an_exception", reason, label: "Marked not an exception" })
          }
        />
      )}
    </div>
  );
}
