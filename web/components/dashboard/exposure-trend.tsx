"use client";

import { Area, AreaChart, CartesianGrid, Tooltip, XAxis, YAxis } from "recharts";
import { ChartContainer, type ChartConfig } from "@/components/ui/chart";
import { plotValue } from "@/lib/charts";
import { safeMoney } from "@/lib/format";

const config = { v: { label: "Exposure", color: "var(--chart-1)" } } satisfies ChartConfig;

type Point = { month: string; amount: string };

/** Exposure by payment month. Values are plotted as numbers; labels always use the exact strings. */
export function ExposureTrend({ data, compact = false }: { data: Point[]; compact?: boolean }) {
  const points = data.map((d) => ({ ...d, v: plotValue(d.amount) }));
  return (
    <ChartContainer
      config={config}
      className={compact ? "aspect-auto h-8 w-full" : "aspect-auto h-64 w-full"}
      role="img"
      aria-label={`Exposure by payment month: ${data.map((d) => `${d.month} ${safeMoney(d.amount)}`).join(", ")}`}
    >
      <AreaChart data={points} margin={compact ? { top: 2, right: 2, bottom: 2, left: 2 } : { top: 8, right: 8, bottom: 0, left: 0 }}>
        {!compact && <CartesianGrid vertical={false} />}
        {!compact && <XAxis dataKey="month" tickLine={false} axisLine={false} />}
        {!compact && <YAxis hide />}
        {!compact && (
          <Tooltip
            content={({ active, payload }) =>
              active && payload?.[0] ? (
                <div className="rounded-md border bg-popover px-2 py-1 text-xs text-popover-foreground shadow-sm">
                  {payload[0].payload.month}: {safeMoney(payload[0].payload.amount)}
                </div>
              ) : null
            }
          />
        )}
        <Area
          dataKey="v"
          type="monotone"
          stroke="var(--color-v)"
          fill="var(--color-v)"
          fillOpacity={compact ? 0.15 : 0.2}
          strokeWidth={1.5}
          dot={!compact && points.length < 24}
          isAnimationActive={false}
        />
      </AreaChart>
    </ChartContainer>
  );
}
