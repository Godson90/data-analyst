"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useMemo } from "react";
import { StateBadge } from "@/components/state-badge";
import type { CaseSummary } from "@/lib/api";
import { safeMoney, shortIds } from "@/lib/format";
import { useListKeys } from "@/lib/use-list-keys";
import { cn } from "@/lib/utils";

const casePath = (id: string) => `/cases/${encodeURIComponent(id)}`;

type RowProps = ReturnType<typeof useListKeys>["rowProps"];

/**
 * One card per case; the whole card is the link. Rendered next to the desktop table or
 * list and shown below the sm breakpoint, so the short id is never squeezed into a column.
 * Pass `rowProps` when a parent already owns J/K for both layouts.
 */
export function CaseCardList({
  cases,
  ids,
  rowProps,
  userNames,
  showAssignee = false,
  className,
}: {
  cases: CaseSummary[];
  ids: Map<string, string>;
  rowProps?: RowProps;
  userNames?: Record<string, string>;
  showAssignee?: boolean;
  className?: string;
}) {
  return (
    <ul aria-label="Cases" className={cn("space-y-2", className)}>
      {cases.map((c, i) => (
        <li
          key={c.case_id}
          {...rowProps?.(i)}
          className="rounded-lg border aria-selected:bg-brand/15 aria-selected:outline aria-selected:-outline-offset-1 aria-selected:outline-brand"
        >
          <Link href={casePath(c.case_id)} className="block space-y-1.5 rounded-lg p-3 text-sm hover:bg-muted/50">
            <span className="flex items-center justify-between gap-2">
              <span className="flex items-center gap-2">
                <span
                  aria-hidden
                  className={cn("size-2 shrink-0 rounded-full", c.state === "needs_follow_up" ? "bg-chart-3" : c.state === "open" ? "bg-chart-1" : "bg-muted-foreground/50")}
                />
                <span className="whitespace-nowrap font-medium tabular-nums">{ids.get(c.case_id)}</span>
              </span>
              <StateBadge state={c.state} />
            </span>
            <span className="block truncate">{c.entity_key}</span>
            <span className="flex items-baseline justify-between gap-2 text-muted-foreground">
              <span className="min-w-0 truncate">{c.rule_id}</span>
              <span className="shrink-0 tabular-nums">
                <span className="font-medium text-foreground">{safeMoney(c.amount_at_risk)}</span>
                <span aria-hidden> · </span>
                <span className="sr-only">score </span>
                {c.score.toFixed(2)}
              </span>
            </span>
            {showAssignee && (
              <span className="block truncate text-xs text-muted-foreground">
                {c.assignees.map((id) => userNames?.[id] ?? id).join(", ") || "Unassigned"}
              </span>
            )}
          </Link>
        </li>
      ))}
    </ul>
  );
}

/** Cards that handle their own J/K/Enter (used where no table owns the keys). */
export function CaseCards({
  cases,
  userNames,
  showAssignee,
  className,
}: {
  cases: CaseSummary[];
  userNames?: Record<string, string>;
  showAssignee?: boolean;
  className?: string;
}) {
  const router = useRouter();
  const ids = useMemo(() => shortIds(cases.map((c) => c.case_id)), [cases]);
  const { rowProps } = useListKeys({
    count: cases.length,
    onOpen: (i) => router.push(casePath(cases[i].case_id)),
    requireShown: true,
  });
  return (
    <CaseCardList
      cases={cases}
      ids={ids}
      rowProps={rowProps}
      userNames={userNames}
      showAssignee={showAssignee}
      className={className}
    />
  );
}
