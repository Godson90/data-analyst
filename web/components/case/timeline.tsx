import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import type { CaseDetail } from "@/lib/api";
import { timeAgo } from "@/lib/format";
import { cn } from "@/lib/utils";

const STATE_EVENT: Record<string, string> = {
  confirmed: "Confirmed",
  not_an_exception: "Marked not an exception",
  needs_follow_up: "Marked for follow-up",
  referral_pending_second: "Referral approved (first sign-off)",
  referral_approved: "Referral approved",
};

type Item = { ts: string | null; text: string; detail?: string; flag?: boolean };

/** Flag, state changes, reassignments and notes, oldest first. */
export function timelineItems(c: CaseDetail, names: Record<string, string>): Item[] {
  const name = (id: string) => names[id] ?? id;
  const dated: Item[] = [
    ...c.history.map((h): Item => {
      if (h.event === "assignment") return { ts: h.ts, text: `Reassigned to ${name(h.to ?? "")}`, detail: `by ${name(h.actor)}` };
      const what = STATE_EVENT[h.to_state ?? ""] ?? `Moved to ${h.to_state}`;
      return { ts: h.ts, text: `${what} by ${name(h.actor)}`, detail: h.reason || undefined };
    }),
    ...c.notes.map((n): Item => ({ ts: n.created_at, text: `Note added · ${name(n.author)}` })),
  ];
  dated.sort((a, b) => Date.parse(a.ts!) - Date.parse(b.ts!));
  const flagged: Item = {
    ts: null,
    text: `Flagged by ${c.rule_id}${c.rule_version ? ` v${c.rule_version}` : ""}`,
    flag: true,
  };
  return [flagged, ...dated];
}

export function Timeline({ case: c, names }: { case: CaseDetail; names: Record<string, string> }) {
  const items = timelineItems(c, names);
  return (
    <Card size="sm" className="min-w-0">
      <CardHeader>
        <CardTitle>Timeline</CardTitle>
      </CardHeader>
      <CardContent>
        <ol className="space-y-2 text-sm">
          {items.map((it, i) => (
            <li key={i} className="flex gap-2">
              <span
                aria-hidden
                className={cn("mt-1.5 size-2 shrink-0 rounded-full", it.flag ? "bg-primary" : "bg-muted-foreground/60")}
              />
              <div className="min-w-0 flex-1">
                <p>
                  {it.text}
                  {it.ts && (
                    <>
                      {" "}
                      <time dateTime={it.ts} title={it.ts} className="text-muted-foreground">
                        · {timeAgo(it.ts)}
                      </time>
                    </>
                  )}
                </p>
                {it.detail && (
                  <p className="whitespace-pre-wrap break-words text-muted-foreground">{it.detail}</p>
                )}
              </div>
            </li>
          ))}
        </ol>
      </CardContent>
    </Card>
  );
}
