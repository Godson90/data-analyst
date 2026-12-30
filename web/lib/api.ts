import "server-only";
import { getSession } from "./session";

export class ApiError extends Error {
  readonly status: number;
  /** The API's `detail` message, when it sent one. */
  readonly detail?: string;
  /** The API answered 401 with `insufficient_claims` (the token lacks MFA): the session is invalid. */
  readonly insufficientClaims: boolean;
  constructor(status: number, detail?: string, insufficientClaims = false) {
    super(`API request failed with status ${status}`);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
    this.insufficientClaims = insufficientClaims;
  }
}

export type Role = "auditor" | "supervisor" | "oversight" | "qa" | "data_steward" | "admin";
export type CaseState =
  | "open"
  | "needs_follow_up"
  | "confirmed"
  | "not_an_exception"
  | "referral_pending_second"
  | "referral_approved";

export type Me = { user_id: string; display_name: string; roles: Role[] };
export type UserInfo = { user_id: string; display_name: string; roles: Role[] };

export type CaseSummary = {
  case_id: string;
  rule_id: string;
  rule_version: string;
  domain: string;
  entity_key: string;
  evidence_ids: string[];
  amount_at_risk: string;
  score: number;
  reason: string;
  state: CaseState;
  assignees: string[];
  confirmed_by: string | null;
  referred_by: string | null;
  vendor_name: string | null;
};

export type HistoryEntry = {
  ts: string;
  actor: string;
  /** Present on state changes. */
  from_state?: string;
  to_state?: string;
  reason?: string;
  /** Present on reassignments (`event: "assignment"`). */
  event?: string;
  from?: string[];
  to?: string;
};

export type Note = { author: string; created_at: string; text: string };

/** A supervisory review note (T7); open until someone other than its author resolves it. */
export type ReviewNote = {
  id: number;
  run_id: string | null;
  author: string;
  body: string;
  created_at: string;
  resolution: string | null;
  resolved_by: string | null;
  resolved_at: string | null;
};
export type IndependenceStatement = { user_id: string; statement: string; parties_checked: string[]; created_at: string };
export type ReferralApproval = { approver: string; created_at: string };

export type CaseDetail = CaseSummary & {
  history: HistoryEntry[];
  notes: Note[];
  /** Absent only from older fixtures; the API always sends these. */
  review_notes?: ReviewNote[];
  independence?: IndependenceStatement[];
  referral_approvals?: ReferralApproval[];
};

export type EvidencePayment = {
  payment_id: string;
  pay_date: string | null;
  invoice_no: string | null;
  invoice_date: string | null;
  amount: string | null;
  agency: string | null;
  po_id: string | null;
  cardholder_id: string | null;
};

export type Evidence = {
  payments: EvidencePayment[];
  matching_fields: string[];
  vendor: { vendor_id: string; name: string } | null;
  employee: { employee_id: string } | null;
  exclusion: { source: string; listed_name: string; basis: string } | null;
};

export type Stats = {
  totals: {
    amount_at_risk: string;
    cases: number;
    by_state: Record<CaseState, number>;
    confirm_rate: number | null;
    referrals_approved: number;
    awaiting_referral: number;
  };
  by_rule: { rule_id: string; count: number; amount: string }[];
  top_vendors: { vendor_id: string; name: string | null; count: number; amount: string }[];
  agency_rule: { agency: string; rule_id: string; count: number; amount: string }[];
  monthly: { month: string; amount: string }[];
};

export type AuditRecord = {
  seq: number;
  ts: string;
  actor: string;
  action: string;
  target: string;
  detail: Record<string, unknown>;
  prev_hash: string;
  hash: string;
};

export type AuditPage = { records: AuditRecord[]; verified: boolean; reason?: string | null };

const CASE_ID_RE = /^[0-9a-f]{64}$/;

/** ApiError for a non-2xx answer; a 401 `insufficient_claims` is flagged so callers send the user to sign in again. */
async function apiError(res: Response): Promise<ApiError> {
  const claims = res.status === 401 && (res.headers.get("WWW-Authenticate") ?? "").includes("insufficient_claims");
  return new ApiError(res.status, await errorDetail(res), claims);
}

async function errorDetail(res: Response): Promise<string | undefined> {
  try {
    const body: unknown = await res.json();
    if (typeof body === "object" && body !== null && "detail" in body) {
      const d = (body as { detail: unknown }).detail;
      return typeof d === "string" ? d : undefined;
    }
  } catch {
    // body was not JSON
  }
  return undefined;
}

async function request<T>(path: string, init?: { method: "POST"; body?: unknown }): Promise<T> {
  const session = await getSession();
  if (!session) throw new ApiError(401);
  const headers: Record<string, string> = {
    Authorization: `Bearer ${session.token}`,
    Accept: "application/json",
  };
  if (init?.body !== undefined) headers["Content-Type"] = "application/json";
  const res = await fetch(`${session.apiBase.replace(/\/+$/, "")}${path}`, {
    method: init?.method ?? "GET",
    headers,
    body: init?.body === undefined ? undefined : JSON.stringify(init.body),
    cache: "no-store",
  });
  if (!res.ok) throw await apiError(res);
  return (await res.json()) as T;
}

/** Case ids are 64 hex chars; anything else cannot exist, so answer 404 without a request. */
function casePath(id: string, suffix = ""): string {
  if (!CASE_ID_RE.test(id)) throw new ApiError(404);
  return `/cases/${id}${suffix}`;
}

export const getMe = () => request<Me>("/me");
export const listUsers = () => request<UserInfo[]>("/users");
export const listCases = () => request<CaseSummary[]>("/cases");
export const getStats = () => request<Stats>("/stats");
export type AuditKind = "all" | "changes" | "denied" | "agent";
export const getAudit = (before?: number, kind: AuditKind = "changes") =>
  request<AuditPage>(`/audit?limit=50&kind=${kind}${before === undefined ? "" : `&before=${before}`}`);

export const getCase = async (id: string) => request<CaseDetail>(casePath(id));
export const getEvidence = async (id: string) => request<Evidence>(casePath(id, "/evidence"));
export const getNotes = async (id: string) => request<Note[]>(casePath(id, "/notes"));

export const postDisposition = async (id: string, state: CaseState, reason: string) =>
  request<CaseDetail>(casePath(id, "/disposition"), { method: "POST", body: { state, reason } });
export const postReferral = async (id: string, reason: string) =>
  request<CaseDetail>(casePath(id, "/referral"), { method: "POST", body: { reason } });
export const postNote = async (id: string, text: string) =>
  request<CaseDetail>(casePath(id, "/notes"), { method: "POST", body: { text } });
export const postAssignment = async (id: string, assignee: string) =>
  request<CaseDetail>(casePath(id, "/assignment"), { method: "POST", body: { assignee } });

export type Citation = {
  source_type: "payment" | "vendor" | "employee_match" | "exclusion" | "document" | "finding";
  source_id: string;
  page?: number | null;
  quote?: string | null;
};
export type Verdict = "agree" | "disagree" | "could_not_trace";
/** The latest verification per verifier, newest first. */
export type Verification = { verifier: string; verdict: Verdict; note: string; created_at: string };
export type Claim = {
  id: string;
  verifications?: Verification[];
  text: string;
  citations: Citation[];
  status: "supported" | "unsupported" | "removed";
  checked: boolean;
  critic_note?: string | null;
};
export type DossierSection = { name: string; claims: Claim[]; placeholder?: string | null };
export type Dossier = { run_id: string; created_at: string; sections: DossierSection[]; workpaper_md: string };
export type DossierRun = {
  run_id: string;
  status: "queued" | "running" | "succeeded" | "failed";
  current_step: string | null;
  error: string | null;
  created_at: string;
  updated_at: string;
};
export type DossierState = { run: DossierRun | null; dossier: Dossier | null };

export const getDossier = async (id: string) => request<DossierState>(casePath(id, "/dossier"));
export const postDossierRun = async (id: string) =>
  request<{ run_id: string }>(casePath(id, "/dossier/runs"), { method: "POST" });

/** Claim ids come from the dossier; only plain ids are ever put in a request path. */
const CLAIM_ID_RE = /^[A-Za-z0-9:_-]{1,64}$/;

export const postVerification = async (id: string, claimId: string, verdict: Verdict, note: string) => {
  if (!CLAIM_ID_RE.test(claimId)) throw new ApiError(404);
  return request<{ claim_id: string; verdict: Verdict; verifier: string }>(
    casePath(id, `/dossier/claims/${claimId}/verification`),
    { method: "POST", body: { verdict, note } },
  );
};

export type WorkpaperVersion = { id: number; author: string; body_md: string; created_at: string };
/** The AI draft, the auditor's current text (the draft until a version is saved), versions newest first, and a unified diff. */
export type WorkpaperView = { ai_draft: string; current: string; versions: WorkpaperVersion[]; diff: string };

export const getWorkpaper = async (id: string) => request<WorkpaperView>(casePath(id, "/dossier/workpaper"));
export const postWorkpaper = async (id: string, bodyMd: string) =>
  request<WorkpaperView>(casePath(id, "/dossier/workpaper"), { method: "POST", body: { body_md: bodyMd } });

export const postReviewNote = async (id: string, body: string) =>
  request<CaseDetail>(casePath(id, "/review-notes"), { method: "POST", body: { body } });
export const postResolution = async (id: string, noteId: number, resolution: string) => {
  if (!Number.isSafeInteger(noteId) || noteId < 1) throw new ApiError(404);
  return request<CaseDetail>(casePath(id, `/review-notes/${noteId}/resolution`), { method: "POST", body: { resolution } });
};
export const postIndependence = async (id: string, statement: string, partiesChecked: string[]) =>
  request<CaseDetail>(casePath(id, "/independence"), {
    method: "POST",
    body: { statement, parties_checked: partiesChecked },
  });

/** The raw export zip response (the caller streams it on); throws ApiError for any non-2xx answer. */
export type ExportFormat = "pdf" | "zip";

/** The case export: the workpaper PDF, or the evidence bundle zip (manifest, hashes, audit excerpt). */
export async function fetchExport(id: string, format: ExportFormat = "zip"): Promise<Response> {
  const path = casePath(id, "/export") + (format === "pdf" ? "?format=pdf" : "");
  const session = await getSession();
  if (!session) throw new ApiError(401);
  const res = await fetch(`${session.apiBase.replace(/\/+$/, "")}${path}`, {
    headers: { Authorization: `Bearer ${session.token}`, Accept: format === "pdf" ? "application/pdf" : "application/zip" },
    cache: "no-store",
  });
  if (!res.ok) throw await apiError(res);
  return res;
}

const DOC_ID_RE = /^D\d{5}$/;

/** The raw PDF response (the caller streams it on); throws ApiError for any non-2xx answer. */
export async function fetchDocument(id: string, docId: string): Promise<Response> {
  if (!DOC_ID_RE.test(docId)) throw new ApiError(404);
  const session = await getSession();
  if (!session) throw new ApiError(401);
  const res = await fetch(`${session.apiBase.replace(/\/+$/, "")}${casePath(id, `/documents/${docId}`)}`, {
    headers: { Authorization: `Bearer ${session.token}`, Accept: "application/pdf" },
    cache: "no-store",
  });
  if (!res.ok) throw await apiError(res);
  return res;
}
