"use client";

import { Cell, Pie, PieChart, Tooltip } from "recharts";
import { ChartContainer, type ChartConfig } from "@/components/ui/chart";
import type { CaseState } from "@/lib/api";
import { donutData } from "@/lib/charts";

const COLORS: Record<CaseState, string> = {
  open: "var(--chart-1)",
  needs_follow_up: "var(--chart-3)",
  confirmed: "var(--chart-2)",
  referral_pending_second: "color-mix(in oklch, var(--chart-2) 50%, var(--chart-4))",
  referral_approved: "var(--chart-4)",
  not_an_exception: "var(--chart-5)",
};

const config: ChartConfig = Object.fromEntries(
  Object.entries(COLORS).map(([k, color]) => [k, { label: k, color }]),
);

export function StateDonut({ byState, size = 110 }: { byState: Record<string, number>; size?: number }) {
  const data = donutData(byState);
  const total = data.reduce((n, d) => n + d.count, 0);
  const plotted = total === 0 ? [{ state: "not_an_exception" as const, label: "No cases", count: 1 }] : data;
  return (
    <div className="flex items-center gap-4">
      <ChartContainer
        config={config}
        className="aspect-square shrink-0"
        style={{ width: size, height: size }}
        role="img"
        aria-label={`Cases by state: ${data.map((d) => `${d.label} ${d.count}`).join(", ")}`}
      >
        <PieChart>
          <Tooltip
            content={({ active, payload }) =>
              active && payload?.[0] && total > 0 ? (
                <div className="rounded-md border bg-popover px-2 py-1 text-xs text-popover-foreground shadow-sm">
                  {payload[0].payload.label}: {payload[0].payload.count}
                </div>
              ) : null
            }
          />
          <Pie data={plotted} dataKey="count" nameKey="label" innerRadius="62%" outerRadius="100%" strokeWidth={0} isAnimationActive={false}>
            {plotted.map((d) => (
              <Cell key={d.state} fill={COLORS[d.state]} fillOpacity={total === 0 ? 0.3 : 1} />
            ))}
          </Pie>
        </PieChart>
      </ChartContainer>
      <ul className="space-y-1 text-sm">
        {data.map((d) => (
          <li key={d.state} className="flex items-center gap-2">
            <span aria-hidden className="size-2 rounded-full" style={{ background: COLORS[d.state] }} />
            <span className="text-muted-foreground">{d.label}</span>
            <span className="ml-auto pl-3 font-medium tabular-nums">{d.count}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}
