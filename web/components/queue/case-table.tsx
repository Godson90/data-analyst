"use client";

import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useMemo } from "react";
import { ArrowDownIcon, ArrowUpIcon } from "lucide-react";
import { StateBadge } from "@/components/state-badge";
import { Button } from "@/components/ui/button";
import type { CaseSummary } from "@/lib/api";
import { safeMoney, shortIds } from "@/lib/format";
import {
  PAGE_SIZE,
  applyFilter,
  pageCount,
  paginate,
  parseParams,
  sortCases,
  toParams,
  type QueueFilter,
  type SortKey,
  type TableParams,
} from "@/lib/queue";
import { useListKeys } from "@/lib/use-list-keys";
import { cn } from "@/lib/utils";
import { CaseCardList } from "./case-cards";
import { Filters } from "./filters";
import { SavedViewsMenu } from "./saved-views";

const casePath = (id: string) => `/cases/${encodeURIComponent(id)}`;

function SortHead({
  label,
  by,
  params,
  onSort,
  className,
}: {
  label: string;
  by: SortKey;
  params: TableParams;
  onSort: (by: SortKey) => void;
  className?: string;
}) {
  const active = params.sort === by;
  return (
    <th
      scope="col"
      aria-sort={active ? (params.dir === "asc" ? "ascending" : "descending") : "none"}
      className={cn("h-8 px-2 font-medium", className)}
    >
      <button type="button" onClick={() => onSort(by)} className="inline-flex items-center gap-1 hover:text-foreground">
        {label}
        {active && (params.dir === "asc" ? <ArrowUpIcon className="size-3" aria-hidden /> : <ArrowDownIcon className="size-3" aria-hidden />)}
      </button>
    </th>
  );
}

export function CaseTable({
  cases,
  userNames,
  showAssignee = false,
}: {
  cases: CaseSummary[];
  /** user id to display name; supplies the assignee column and filter. */
  userNames?: Record<string, string>;
  showAssignee?: boolean;
}) {
  const router = useRouter();
  const pathname = usePathname();
  const search = useSearchParams();
  const params = useMemo(() => parseParams(new URLSearchParams(search.toString())), [search]);
  const ids = useMemo(() => shortIds(cases.map((c) => c.case_id)), [cases]);
  const rules = useMemo(() => [...new Set(cases.map((c) => c.rule_id))].sort(), [cases]);
  const nameOf = (id: string) => userNames?.[id] ?? id;

  const filtered = useMemo(
    () => sortCases(applyFilter(cases, params.filter, ids), params.sort, params.dir),
    [cases, params, ids],
  );
  const pages = pageCount(filtered.length);
  const page = Math.min(params.page, pages);
  const rows = paginate(filtered, page);

  function update(next: TableParams) {
    const qs = toParams(next, new URLSearchParams(search.toString())).toString();
    router.replace(qs ? `${pathname}?${qs}` : pathname, { scroll: false });
  }
  const setFilter = (filter: QueueFilter) => update({ ...params, filter, page: 1 });
  const onSort = (by: SortKey) =>
    update({ ...params, sort: by, dir: params.sort === by && params.dir === "desc" ? "asc" : "desc", page: 1 });

  // One J/K handler for both layouts; the table and the cards register the same rows.
  const { rowProps } = useListKeys({
    count: rows.length,
    onOpen: (i) => router.push(casePath(rows[i].case_id)),
  });

  const assigneeOptions = showAssignee
    ? [...new Set(cases.flatMap((c) => c.assignees))].sort().map((id) => ({ id, label: nameOf(id) }))
    : undefined;
  const colSpan = showAssignee ? 7 : 6;

  return (
    <div className="space-y-3">
      <SavedViewsMenu filter={params.filter} onApply={setFilter} />
      <Filters filter={params.filter} onChange={setFilter} rules={rules} assignees={assigneeOptions} />
      <CaseCardList
        className="sm:hidden"
        cases={rows}
        ids={ids}
        rowProps={rowProps}
        userNames={userNames}
        showAssignee={showAssignee}
      />
      {rows.length === 0 && (
        <p className="rounded-lg border px-2 py-8 text-center text-sm text-muted-foreground sm:hidden">
          No cases match these filters.
        </p>
      )}
      <div className="hidden overflow-x-auto rounded-lg border sm:block">
        <table className="w-full text-sm">
          <caption className="sr-only">Machine-flagged cases. Press J and K to move, Enter to open.</caption>
          <thead className="border-b text-left text-xs text-muted-foreground">
            <tr>
              <th scope="col" className="h-8 w-6 px-2">
                <span className="sr-only">Status</span>
              </th>
              <SortHead label="Case" by="vendor" params={params} onSort={onSort} />
              <SortHead label="Rule" by="rule" params={params} onSort={onSort} />
              <SortHead label="Amount at risk" by="amount" params={params} onSort={onSort} className="text-right" />
              <SortHead label="Score" by="score" params={params} onSort={onSort} className="text-right" />
              <SortHead label="State" by="state" params={params} onSort={onSort} />
              {showAssignee && (
                <th scope="col" className="h-8 px-2 font-medium">
                  Assignee
                </th>
              )}
            </tr>
          </thead>
          <tbody>
            {rows.length === 0 && (
              <tr>
                <td colSpan={colSpan} className="px-2 py-8 text-center text-muted-foreground">
                  No cases match these filters.
                </td>
              </tr>
            )}
            {rows.map((c, i) => (
              <tr
                key={c.case_id}
                {...rowProps(i)}
                onClick={() => router.push(casePath(c.case_id))}
                className="cursor-pointer border-b last:border-0 hover:bg-muted/50 aria-selected:bg-brand/15 aria-selected:outline aria-selected:-outline-offset-1 aria-selected:outline-brand"
              >
                <td className="px-2 py-1.5">
                  <span
                    aria-hidden
                    className={cn("block size-2 rounded-full", c.state === "needs_follow_up" ? "bg-chart-3" : c.state === "open" ? "bg-chart-1" : "bg-muted-foreground/50")}
                  />
                </td>
                <td className="min-w-56 px-2 py-1.5 font-medium">
                  <Link href={casePath(c.case_id)} className="block hover:underline" onClick={(e) => e.stopPropagation()}>
                    {ids.get(c.case_id)} · {c.entity_key}
                  </Link>
                </td>
                <td className="whitespace-nowrap px-2 py-1.5 text-muted-foreground">{c.rule_id}</td>
                <td className="whitespace-nowrap px-2 py-1.5 text-right tabular-nums">{safeMoney(c.amount_at_risk)}</td>
                <td className="px-2 py-1.5 text-right tabular-nums text-muted-foreground">{c.score.toFixed(2)}</td>
                <td className="px-2 py-1.5">
                  <StateBadge state={c.state} />
                </td>
                {showAssignee && (
                  <td className="whitespace-nowrap px-2 py-1.5 text-muted-foreground">
                    {c.assignees.map(nameOf).join(", ") || "Unassigned"}
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="flex items-center justify-between text-xs text-muted-foreground">
        <span>
          {filtered.length === 0
            ? "0 cases"
            : `${(page - 1) * PAGE_SIZE + 1}–${(page - 1) * PAGE_SIZE + rows.length} of ${filtered.length} cases`}
        </span>
        <div className="flex items-center gap-2">
          <Button variant="outline" size="xs" disabled={page <= 1} onClick={() => update({ ...params, page: page - 1 })}>
            Previous
          </Button>
          <span className="tabular-nums">
            Page {page} of {pages}
          </span>
          <Button variant="outline" size="xs" disabled={page >= pages} onClick={() => update({ ...params, page: page + 1 })}>
            Next
          </Button>
        </div>
      </div>
    </div>
  );
}
