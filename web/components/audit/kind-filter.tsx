import Link from "next/link";
import type { AuditKind } from "@/lib/api";
import { cn } from "@/lib/utils";

export const AUDIT_KINDS: { kind: AuditKind; label: string }[] = [
  { kind: "changes", label: "Changes" },
  { kind: "denied", label: "Denied" },
  { kind: "agent", label: "Agent" },
  { kind: "all", label: "All" },
];

/** Segmented control: plain links that set the `kind` search param, so it works without client JS. */
export function KindFilter({ value }: { value: AuditKind }) {
  return (
    <nav aria-label="Audit record kind" className="inline-flex rounded-lg border p-0.5 text-sm">
      {AUDIT_KINDS.map(({ kind, label }) => (
        <Link
          key={kind}
          href={`/audit?kind=${kind}`}
          aria-current={kind === value ? "page" : undefined}
          className={cn(
            "inline-flex h-7 items-center rounded-md px-3 text-muted-foreground hover:text-foreground",
            kind === value && "bg-muted font-medium text-foreground",
          )}
        >
          {label}
        </Link>
      ))}
    </nav>
  );
}
