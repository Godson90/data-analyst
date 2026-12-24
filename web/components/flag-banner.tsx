import { InfoIcon } from "lucide-react";

export function FlagBanner() {
  return (
    <div
      role="note"
      className="flex items-start gap-2 rounded-md border border-border bg-card px-3 py-2 text-sm text-muted-foreground"
    >
      <InfoIcon className="mt-0.5 size-4 shrink-0" aria-hidden />
      <p>Flags are anomalies that require auditor verification. They are not findings of wrongdoing.</p>
    </div>
  );
}
