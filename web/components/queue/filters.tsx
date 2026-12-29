"use client";

import { SlidersHorizontalIcon } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle, SheetTrigger } from "@/components/ui/sheet";
import { stateLabel } from "@/lib/format";
import type { QueueFilter } from "@/lib/queue";
import { cn } from "@/lib/utils";

const STATES = ["open", "needs_follow_up", "confirmed", "referral_pending_second", "referral_approved", "not_an_exception"];

function toggle(list: string[] | undefined, value: string): string[] | undefined {
  const cur = list ?? [];
  const next = cur.includes(value) ? cur.filter((v) => v !== value) : [...cur, value];
  return next.length ? next : undefined;
}

function Chip({ on, onClick, children }: { on: boolean; onClick: () => void; children: React.ReactNode }) {
  return (
    <button
      type="button"
      aria-pressed={on}
      onClick={onClick}
      className={cn(
        "h-6 rounded-md border px-2 text-xs transition-colors hover:bg-muted",
        on ? "border-brand bg-brand/20 text-foreground" : "border-border text-muted-foreground",
      )}
    >
      {children}
    </button>
  );
}

function activeCount(f: QueueFilter): number {
  return [f.q, f.minScore, f.minAmount, f.assignee, f.vendor, f.states, f.rules].filter((v) => v !== undefined && v !== "").length;
}

/** The filter controls inline from sm up; below it, behind a "Filters" button that opens a sheet. */
export function Filters(props: FiltersProps) {
  const active = activeCount(props.filter);
  return (
    <>
      <div className="hidden sm:block">
        <FilterControls {...props} />
      </div>
      <div className="sm:hidden">
        <Sheet>
          <SheetTrigger render={<Button variant="outline" className="h-11 px-3" />}>
            <SlidersHorizontalIcon aria-hidden />
            Filters{active > 0 ? ` (${active})` : ""}
          </SheetTrigger>
          <SheetContent side="bottom" className="max-h-[85svh] overflow-y-auto">
            <SheetHeader>
              <SheetTitle>Filters</SheetTitle>
              <SheetDescription>Narrow the list; results update as you change a field.</SheetDescription>
            </SheetHeader>
            <div className="px-4 pb-4">
              <FilterControls {...props} />
            </div>
          </SheetContent>
        </Sheet>
      </div>
    </>
  );
}

type FiltersProps = {
  filter: QueueFilter;
  onChange: (f: QueueFilter) => void;
  rules: string[];
  /** Assignee options (user id and label); the control is hidden when absent. */
  assignees?: { id: string; label: string }[];
};

function FilterControls({
  filter,
  onChange,
  rules,
  assignees,
}: FiltersProps) {
  const set = (patch: Partial<QueueFilter>) => onChange({ ...filter, ...patch });
  const num = "h-7 w-24 text-sm tabular-nums";
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <Input
          type="search"
          aria-label="Search cases"
          placeholder="Search id, vendor or rule"
          className="h-7 w-full text-sm sm:w-64"
          value={filter.q ?? ""}
          onChange={(e) => set({ q: e.target.value || undefined })}
        />
        <label className="flex items-center gap-1 text-xs text-muted-foreground">
          Min score
          <Input
            type="number"
            min={0}
            max={1}
            step={0.05}
            className={num}
            value={filter.minScore ?? ""}
            onChange={(e) => set({ minScore: e.target.value === "" ? undefined : Number(e.target.value) })}
          />
        </label>
        <label className="flex items-center gap-1 text-xs text-muted-foreground">
          Min amount
          <Input
            type="text"
            inputMode="decimal"
            placeholder="0.00"
            className={num}
            value={filter.minAmount ?? ""}
            onChange={(e) => set({ minAmount: e.target.value || undefined })}
          />
        </label>
        {assignees && (
          <label className="flex items-center gap-1 text-xs text-muted-foreground">
            Assignee
            <select
              className="h-7 rounded-lg border border-input bg-background px-2 text-sm text-foreground"
              value={filter.assignee ?? ""}
              onChange={(e) => set({ assignee: e.target.value || undefined })}
            >
              <option value="">Anyone</option>
              {assignees.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.label}
                </option>
              ))}
            </select>
          </label>
        )}
      </div>
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="text-xs text-muted-foreground">State</span>
        {STATES.map((s) => (
          <Chip key={s} on={filter.states?.includes(s) ?? false} onClick={() => set({ states: toggle(filter.states, s) })}>
            {stateLabel(s)}
          </Chip>
        ))}
        {rules.length > 1 && (
          <>
            <span className="ml-2 text-xs text-muted-foreground">Rule</span>
            {rules.map((r) => (
              <Chip key={r} on={filter.rules?.includes(r) ?? false} onClick={() => set({ rules: toggle(filter.rules, r) })}>
                {r}
              </Chip>
            ))}
          </>
        )}
      </div>
    </div>
  );
}
