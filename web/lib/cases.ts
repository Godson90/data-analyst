export type CaseSummary = {
  case_id: string;
  rule_id: string;
  rule_version?: string;
  entity_key: string;
  amount_at_risk: string;
  score: number;
  state: string;
  reason: string;
};

export type CaseDetail = CaseSummary & {
  domain?: string;
  evidence_ids?: string[];
  assignees?: string[];
  confirmed_by?: string | null;
  referred_by?: string | null;
  history?: unknown[];
};

export class ApiError extends Error {
  readonly status: number;
  constructor(status: number) {
    super(`API request failed with status ${status}`);
    this.name = "ApiError";
    this.status = status;
  }
}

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

export function stateLabel(s: string): string {
  const words = s.replace(/_/g, " ").trim();
  return words.charAt(0).toUpperCase() + words.slice(1);
}

async function getJson<T>(apiBase: string, token: string, path: string): Promise<T> {
  const res = await fetch(`${apiBase.replace(/\/+$/, "")}${path}`, {
    headers: { Authorization: `Bearer ${token}`, Accept: "application/json" },
    cache: "no-store",
  });
  if (!res.ok) throw new ApiError(res.status);
  return (await res.json()) as T;
}

export function fetchCases(apiBase: string, token: string): Promise<CaseSummary[]> {
  return getJson<CaseSummary[]>(apiBase, token, "/cases");
}

const CASE_ID_RE = /^[0-9a-f]{64}$/;

export function fetchCase(apiBase: string, token: string, id: string): Promise<CaseDetail> {
  // Case ids are 64 hex chars; anything else cannot exist, so answer 404 without a request.
  if (!CASE_ID_RE.test(id)) return Promise.reject(new ApiError(404));
  return getJson<CaseDetail>(apiBase, token, `/cases/${encodeURIComponent(id)}`);
}
