import Link from "next/link";
import type { CaseSummary } from "@/lib/api";
import { safeMoney, shortIds } from "@/lib/format";
import { CaseCards } from "@/components/queue/case-cards";
import { cn } from "@/lib/utils";

export function AttentionList({ items }: { items: CaseSummary[] }) {
  if (items.length === 0) return <p className="text-sm text-muted-foreground">Nothing needs attention right now.</p>;
  const ids = shortIds(items.map((c) => c.case_id));
  return (
    <>
      <CaseCards cases={items} className="sm:hidden" />
      <ul className="hidden divide-y text-sm sm:block">
      {items.map((c) => (
        <li key={c.case_id}>
          <Link
            href={`/cases/${encodeURIComponent(c.case_id)}`}
            className="flex items-center gap-3 py-2 hover:bg-muted/50 focus-visible:bg-muted/50"
          >
            <span
              aria-hidden
              className={cn("size-2 shrink-0 rounded-full", c.state === "needs_follow_up" ? "bg-chart-3" : "bg-chart-1")}
            />
            <span className="min-w-0 flex-1 truncate font-medium">
              {ids.get(c.case_id)} · {c.entity_key}
            </span>
            <span className="w-28 truncate text-muted-foreground">{c.rule_id}</span>
            <span className="w-24 text-right tabular-nums">{safeMoney(c.amount_at_risk)}</span>
            <span className="w-12 text-right tabular-nums text-muted-foreground">{c.score.toFixed(2)}</span>
          </Link>
        </li>
      ))}
      </ul>
    </>
  );
}
