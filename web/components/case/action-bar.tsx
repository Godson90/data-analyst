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

const CONFIRM: PendingAction = { kind: "disposition", state: "confirmed", reason: "", label: "Confirmed" };
const FOLLOW_UP: PendingAction = {
  kind: "disposition",
  state: "needs_follow_up",
  reason: "",
  label: "Marked for follow-up",
};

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
  const blockedId = useId();

  const canWork = canWorkCase(me, c);
  const allowed = canWork ? (TRANSITIONS[c.state] ?? []) : [];
  const canConfirm = allowed.includes("confirmed");
  const canDismiss = allowed.includes("not_an_exception");
  const canFollowUp = allowed.includes("needs_follow_up");
  const supervisor = me.roles.includes("supervisor");
  const canRefer = supervisor && c.state === "confirmed";
  const referralBlocked = canRefer && me.user_id === c.confirmed_by;

  const keys = useRef({ canConfirm, canDismiss, canFollowUp, dismissing, onAction });
  useEffect(() => {
    keys.current = { canConfirm, canDismiss, canFollowUp, dismissing, onAction };
  });

  useEffect(() => {
    function onKeyDown(e: KeyboardEvent) {
      const k = keys.current;
      if (e.metaKey || e.ctrlKey || e.altKey || e.repeat || k.dismissing || isTyping(e.target)) return;
      if (e.target instanceof Element && e.target.closest('[role="menu"]')) return; // e.g. the Reassign menu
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
    <div className="flex flex-wrap items-center gap-2">
      {supervisor && (
        <ReassignMenu
          users={users}
          assignees={c.assignees}
          onReassign={(u) => onAction({ kind: "reassign", assignee: u.user_id, label: `Reassigned to ${u.display_name}` })}
        />
      )}
      {canFollowUp && (
        <Button variant="outline" onClick={() => onAction(FOLLOW_UP)} aria-keyshortcuts="F">
          Follow-up <Kbd>F</Kbd>
        </Button>
      )}
      {canDismiss && (
        <Button variant="outline" onClick={() => setDismissing(true)} aria-keyshortcuts="D">
          Not an exception <Kbd>D</Kbd>
        </Button>
      )}
      {canConfirm && (
        <Button onClick={() => onAction(CONFIRM)} aria-keyshortcuts="C">
          Confirm <Kbd>C</Kbd>
        </Button>
      )}
      {canRefer &&
        (referralBlocked ? (
          <Tooltip>
            {/* A disabled button gets no pointer events, so the wrapper carries the tooltip. */}
            <TooltipTrigger render={<span tabIndex={0} className="inline-flex rounded-lg" />}>
              <Button disabled aria-describedby={blockedId}>
                Approve referral
              </Button>
            </TooltipTrigger>
            <TooltipContent>{REFERRAL_BLOCKED}</TooltipContent>
            <span id={blockedId} className="sr-only">
              {REFERRAL_BLOCKED}
            </span>
          </Tooltip>
        ) : (
          <Button onClick={() => onAction({ kind: "referral", label: "Referral approved" })}>Approve referral</Button>
        ))}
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
