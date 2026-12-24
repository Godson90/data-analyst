import { Badge } from "@/components/ui/badge";
import { stateLabel } from "@/lib/format";

export function StateBadge({ state }: { state: string }) {
  const variant = state === "flagged" ? "default" : state === "not_an_exception" ? "outline" : "secondary";
  return <Badge variant={variant}>{stateLabel(state)}</Badge>;
}
