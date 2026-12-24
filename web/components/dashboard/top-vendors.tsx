"use client";

import { Bar, BarChart, LabelList, Tooltip, XAxis, YAxis } from "recharts";
import { ChartContainer, type ChartConfig } from "@/components/ui/chart";
import { plotValue } from "@/lib/charts";
import { safeMoney } from "@/lib/format";

const config = { v: { label: "Exposure", color: "var(--chart-1)" } } satisfies ChartConfig;

export type ExposureItem = { id: string; label: string; amount: string };

const clip = (s: string, n = 22) => (s.length > n ? `${s.slice(0, n - 1)}…` : s);

function LabelTick({ x, y, payload }: { x?: number; y?: number; payload?: { value: string } }) {
  const v = payload?.value ?? "";
  return (
    <text x={x} y={y} dy={4} textAnchor="end" className="fill-muted-foreground text-xs">
      <title>{v}</title>
      {clip(v)}
    </text>
  );
}

/** Horizontal exposure bars, largest first (used for vendors and for rules). */
export function ExposureBars({ items, rowHeight = 28, noun = "Exposure" }: { items: ExposureItem[]; rowHeight?: number; noun?: string }) {
  if (items.length === 0) return <p className="text-sm text-muted-foreground">No flagged exposure to show.</p>;
  const data = items.map((i) => ({ ...i, v: plotValue(i.amount) }));
  return (
    <ChartContainer
      config={config}
      className="aspect-auto w-full"
      style={{ height: data.length * rowHeight + 8 }}
      role="img"
      aria-label={`${noun}: ${items.map((i) => `${i.label} ${safeMoney(i.amount)}`).join(", ")}`}
    >
      <BarChart data={data} layout="vertical" margin={{ top: 0, right: 72, bottom: 0, left: 0 }} barCategoryGap={6}>
        <XAxis type="number" hide />
        <YAxis type="category" dataKey="label" width={150} tickLine={false} axisLine={false} interval={0} tick={<LabelTick />} />
        <Tooltip
          cursor={false}
          content={({ active, payload }) =>
            active && payload?.[0] ? (
              <div className="rounded-md border bg-popover px-2 py-1 text-xs text-popover-foreground shadow-sm">
                {payload[0].payload.label}: {safeMoney(payload[0].payload.amount)}
              </div>
            ) : null
          }
        />
        <Bar dataKey="v" fill="var(--color-v)" radius={3} isAnimationActive={false}>
          <LabelList
            dataKey="amount"
            position="right"
            className="fill-foreground text-xs"
            formatter={(v: unknown) => safeMoney(String(v))}
          />
        </Bar>
      </BarChart>
    </ChartContainer>
  );
}
