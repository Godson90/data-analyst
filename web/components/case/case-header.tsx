"use client";

import Link from "next/link";
import { useState } from "react";
import { CheckIcon, CopyIcon } from "lucide-react";
import { toast } from "sonner";
import { StateBadge } from "@/components/state-badge";
import { Button } from "@/components/ui/button";
import type { CaseDetail, Me, UserInfo } from "@/lib/api";
import { safeMoney, shortIds } from "@/lib/format";
import { applyPending, type PendingAction } from "@/lib/pending";
import { ActionBar } from "./action-bar";
import { usePendingStore } from "./pending-provider";

const RULE_TITLE: Record<string, string> = {
  DUP_PAY: "Potential duplicate payment",
  SPLIT_PO: "Potential split purchase",
  VEND_EMP: "Potential vendor–employee match",
  EXCL_MATCH: "Potential excluded-party payment",
};

let undoToastSeq = 0;

export function caseTitle(c: Pick<CaseDetail, "rule_id" | "entity_key">): string {
  return `${RULE_TITLE[c.rule_id] ?? "Potential exception"} · Vendor ${c.entity_key}`;
}

function CopyId({ id }: { id: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <p className="flex min-w-0 items-center gap-1 text-xs text-muted-foreground">
      <span className="shrink-0">Case ID</span>
      <code className="min-w-0 truncate font-mono">{id}</code>
      <Button
        variant="ghost"
        size="icon-xs"
        aria-label={copied ? "Case ID copied" : "Copy case ID"}
        onClick={async () => {
          try {
            await navigator.clipboard.writeText(id);
            setCopied(true);
            setTimeout(() => setCopied(false), 1500);
          } catch {
            toast.error("The case ID could not be copied.");
          }
        }}
      >
        {copied ? <CheckIcon aria-hidden /> : <CopyIcon aria-hidden />}
      </Button>
    </p>
  );
}

/**
 * Breadcrumb, title, meta line and actions. Shows the case as it will be once any
 * action still in its undo window is saved.
 */
export function CaseHeader({
  case: fetched,
  me,
  users,
  verifiers,
  hasDossier,
}: {
  case: CaseDetail;
  me: Me;
  users: UserInfo[];
  /** Users who verified a claim on the case's dossier. */
  verifiers?: string[];
  hasDossier?: boolean;
}) {
  const store = usePendingStore();
  const c = applyPending(fetched, store.actionsFor(fetched.case_id), me.user_id);
  const names = new Map(users.map((u) => [u.user_id, u.display_name]));
  const assignees = c.assignees.map((id) => names.get(id) ?? id);
  const shortId = shortIds([c.case_id]).get(c.case_id);

  function act(action: PendingAction) {
    // The toast lives only as long as the undo window: sonner pauses its own timer on
    // hover or a hidden tab, so the store closes it when the action is actually sent.
    const toastId = `undo-${++undoToastSeq}`;
    const token = store.schedule(c.case_id, action, { onSend: () => toast.dismiss(toastId) });
    toast(action.label, {
      id: toastId,
      duration: 5000,
      action: {
        label: "Undo",
        onClick: () => {
          if (!store.undo(token)) toast("Already saved");
        },
      },
    });
  }

  return (
    // Below sm the header and its title row dissolve (contents) so the action bar becomes a
    // direct child of <main>; that lets it sit last and stick to the bottom of the viewport.
    <header className="contents sm:block sm:space-y-3">
      <nav aria-label="Breadcrumb" className="text-sm text-muted-foreground">
        <Link href="/queue" className="hover:text-foreground hover:underline">
          My queue
        </Link>{" "}
        / <span aria-current="page">{shortId}</span>
      </nav>
      <div className="contents sm:flex sm:flex-wrap sm:items-start sm:justify-between sm:gap-3">
        <div className="min-w-0 space-y-1.5 sm:flex-1 sm:basis-md">
          <h1 className="text-xl font-semibold tracking-tight text-balance">{caseTitle(c)}</h1>
          <p className="flex flex-wrap items-center gap-x-1.5 gap-y-1 text-sm text-muted-foreground tabular-nums">
            <StateBadge state={c.state} />
            <span>
              {c.rule_id}
              {c.rule_version ? ` v${c.rule_version}` : ""}
            </span>
            <span aria-hidden>·</span>
            <span>score {c.score}</span>
            <span aria-hidden>·</span>
            <span className="font-semibold text-foreground">{safeMoney(c.amount_at_risk)} at risk</span>
            <span aria-hidden>·</span>
            <span>{assignees.length ? `assigned to ${assignees.join(", ")}` : "unassigned"}</span>
          </p>
          <CopyId id={c.case_id} />
        </div>
        <ActionBar case={c} me={me} users={users} verifiers={verifiers} hasDossier={hasDossier} onAction={act} />
      </div>
    </header>
  );
}
