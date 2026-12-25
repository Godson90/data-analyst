import { stateLabel } from "./format";

export type OutcomeLabel = { text: string; ok: boolean };

const NAMED: Record<number, string> = { 401: "Unauthorized", 403: "Denied", 404: "Not found" };

/** What an audit record's `detail.outcome` (the HTTP status the API answered with) means to a reader. */
export function outcomeLabel(detail: Record<string, unknown>): OutcomeLabel {
  const o = detail.outcome ?? detail.result;
  if (typeof o === "number" && Number.isInteger(o)) {
    if (o >= 200 && o < 300) return { text: `OK (${o})`, ok: true };
    return { text: NAMED[o] ? `${NAMED[o]} (${o})` : String(o), ok: false };
  }
  if (typeof o === "string" && o.trim()) return { text: stateLabel(o), ok: true };
  return { text: "Recorded", ok: true };
}
