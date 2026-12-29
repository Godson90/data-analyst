import type { Citation } from "./api";

const MONEY_RE = /^(-)?(\d+)(?:\.(\d*))?$/;

/** Format a decimal string as US dollars using string arithmetic only (no float math). */
export function formatMoney(s: string): string {
  const m = MONEY_RE.exec(s);
  if (!m) throw new Error(`formatMoney: not a decimal number: ${JSON.stringify(s)}`);
  const negative = m[1] === "-";
  let whole = m[2].replace(/^0+(?=\d)/, "");
  const frac = m[3] ?? "";
  let cents = (frac + "00").slice(0, 2);
  if (frac.length > 2 && frac[2] >= "5") {
    // Round half up by incrementing the digit string.
    const digits = (whole + cents).split("");
    let i = digits.length - 1;
    while (i >= 0) {
      if (digits[i] === "9") {
        digits[i] = "0";
        i--;
      } else {
        digits[i] = String(Number(digits[i]) + 1);
        break;
      }
    }
    if (i < 0) digits.unshift("1");
    const all = digits.join("");
    whole = all.slice(0, -2);
    cents = all.slice(-2);
  }
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  const isZero = /^0*$/.test(whole + cents);
  return `${negative && !isZero ? "-" : ""}$${grouped}.${cents}`;
}

/** Like formatMoney, but a malformed amount shows an em dash instead of throwing. */
export function safeMoney(s: string): string {
  try {
    return formatMoney(s);
  } catch {
    return "—";
  }
}

const STATE_NAMES: Record<string, string> = { referral_pending_second: "Awaiting second sign-off" };

export function stateLabel(s: string): string {
  if (Object.hasOwn(STATE_NAMES, s)) return STATE_NAMES[s];
  const words = s.replace(/_/g, " ").trim();
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/**
 * Short display ids: "AUD-" plus the first 6 uppercase hex chars of each id.
 * Distinct ids that would collide at 6 characters get 8 instead.
 */
export function shortIds(ids: string[]): Map<string, string> {
  const groups = new Map<string, Set<string>>();
  for (const id of ids) {
    const key = id.slice(0, 6).toUpperCase();
    const g = groups.get(key) ?? new Set<string>();
    g.add(id);
    groups.set(key, g);
  }
  const out = new Map<string, string>();
  for (const [key, members] of groups) {
    for (const id of members) {
      out.set(id, `AUD-${members.size > 1 ? id.slice(0, 8).toUpperCase() : key}`);
    }
  }
  return out;
}

export function timeAgo(iso: string, now: Date = new Date()): string {
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return "—";
  const secs = Math.max(0, Math.floor((now.getTime() - t) / 1000));
  if (secs < 60) return "just now";
  const mins = Math.floor(secs / 60);
  if (mins < 60) return `${mins}m ago`;
  const hours = Math.floor(mins / 60);
  if (hours < 24) return `${hours}h ago`;
  return `${Math.floor(hours / 24)}d ago`;
}

const SOURCE_TYPE_LABELS: Record<Citation["source_type"], string> = {
  payment: "Payment",
  vendor: "Vendor",
  employee_match: "Employee match",
  exclusion: "Exclusion",
  document: "Document",
  finding: "Finding",
};

/** The only shape of citation id that is ever shown or used to build a link. */
export const SAFE_SOURCE_ID = /^[A-Za-z0-9:_-]{1,64}$/;

/** The citation's source type if it is one of the known ones, else null. */
export function knownSourceType(t: unknown): Citation["source_type"] | null {
  return typeof t === "string" && Object.hasOwn(SOURCE_TYPE_LABELS, t) ? (t as Citation["source_type"]) : null;
}

/** The citation's id if it matches SAFE_SOURCE_ID, else null. */
export function safeSourceId(id: unknown): string | null {
  return typeof id === "string" && SAFE_SOURCE_ID.test(id) ? id : null;
}

/** A positive integer page, else null. */
export function safePage(page: unknown): number | null {
  return typeof page === "number" && Number.isSafeInteger(page) && page > 0 ? page : null;
}

/**
 * A citation chip's visible text, built only from a known source type, an id matching
 * SAFE_SOURCE_ID and an integer page: "Payment P000123", "Document D00007 p.2". An unknown
 * type reads "source" and a bad id "invalid id", so model text never reaches the label.
 */
export function chipLabel(c: Citation): string {
  const type = knownSourceType(c.source_type);
  let id = safeSourceId(c.source_id);
  // Payment ids carry their type as a prefix (`payment:P000123`); show it once.
  if (id && type && id.startsWith(`${type}:`) && id.length > type.length + 1) id = id.slice(type.length + 1);
  const page = safePage(c.page);
  return `${type ? SOURCE_TYPE_LABELS[type] : "source"} ${id ?? "invalid id"}${page ? ` p.${page}` : ""}`;
}
