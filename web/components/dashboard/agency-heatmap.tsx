import { cellKey, heatmapGrid } from "@/lib/charts";
import type { Stats } from "@/lib/api";
import { safeMoney } from "@/lib/format";
import { cn } from "@/lib/utils";

// Sequential ramp, light to strong; level 0 is an empty cell.
const LEVEL_CLASS = [
  "bg-muted",
  "bg-chart-1/20",
  "bg-chart-1/40",
  "bg-chart-1/65",
  "bg-chart-1",
] as const;

export function AgencyHeatmap({ rows, maxAgencies = 8 }: { rows: Stats["agency_rule"]; maxAgencies?: number }) {
  const { agencies, rules, cells } = heatmapGrid(rows);
  if (rows.length === 0) return <p className="text-sm text-muted-foreground">No flagged exposure to show.</p>;
  const shown = agencies.slice(0, maxAgencies);
  return (
    <div className="space-y-1">
      <div
        className="grid items-center gap-0.5 text-xs text-muted-foreground"
        style={{ gridTemplateColumns: `4.5rem repeat(${rules.length}, minmax(0, 1fr))` }}
        role="table"
        aria-label="Flagged exposure by agency and rule"
      >
        <div role="row" className="contents">
          <span role="columnheader" aria-label="Agency" />
          {rules.map((r) => (
            <span key={r} role="columnheader" className="text-center leading-tight [overflow-wrap:break-word]" title={r}>{r.replace(/_/g, "_\u200b")}</span>
          ))}
        </div>
        {shown.map((a) => (
          <div key={a} role="row" className="contents">
            <span role="rowheader" className="truncate pr-1" title={a} data-agency={a}>{a}</span>
            {rules.map((r) => {
              const cell = cells[cellKey(a, r)];
              const level = cell?.level ?? 0;
              return (
                <span
                  key={r}
                  role="cell"
                  data-agency={a}
                  data-rule={r}
                  title={cell ? `${a} / ${r}: ${safeMoney(cell.amount)}` : `${a} / ${r}: none`}
                  className={cn("h-5 rounded-sm", LEVEL_CLASS[level])}
                >
                  <span className="sr-only">{cell ? safeMoney(cell.amount) : "none"}</span>
                </span>
              );
            })}
          </div>
        ))}
      </div>
      {agencies.length > shown.length && (
        <p className="text-xs text-muted-foreground">Showing {shown.length} of {agencies.length} agencies.</p>
      )}
    </div>
  );
}
