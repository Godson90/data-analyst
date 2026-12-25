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

export function stateLabel(s: string): string {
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
