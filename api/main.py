"""Case API: role-gated access to findings, dispositions and two-person referral.

Access rules (a principal with several roles gets the union):
- auditor: reads and dispositions only the cases assigned to them;
- supervisor: reads and dispositions all cases; writes and resolves review notes; approves
  referrals. A referral needs two distinct supervisors, neither of whom confirmed the case or
  verified any of its claims, and no unresolved review note;
- qa: reads all cases (dossiers and workpapers included), verifies claims on any case and
  writes review notes; never dispositions, reassigns, edits workpapers or approves referrals;
- oversight: reads all cases, changes nothing;
- data_steward / admin: no access to case data (403).

A user must record an independence statement on a case before their first disposition,
claim verification, workpaper edit, review-note resolution or referral approval on it
(else 409). A referral approver may not verify claims on that case, before or after.

A case that exists but is not visible to the caller gets the same 404 as an unknown
id, so ids cannot be probed. Every request that reaches a handler is written to the
hash-chained audit log with ``detail.outcome`` = the HTTP status; token failures are
logged as ``anonymous`` / ``auth_failed``. Tokens and headers are never logged.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Annotated, Literal

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field, field_validator, model_validator

from agents.gateway import daily_tokens_used, utc_today
from agents.queue import ActiveJobExists, enqueue
from api import dossier as dossier_db
from api import export, review, settings_api
from api.audit import AuditLog
from api.auth import AuthError, JwtVerifier, MfaRequired, Principal, Role, TokenVerifier
from api.cases import (
    Case,
    CaseState,
    CaseStore,
    InvalidTransition,
    NotPermitted,
    ReviewNoteNotFound,
    ReviewNotesOpen,
)
from api.evidence import EvidenceIndex
from api.stats import compute_stats
from api.text import validate_reason
from api.users import UserDirectory
from common.settings import SettingMissing, audit_verify_seconds
from db.migrate import migrate
from db.pool import make_pool
from db.source import latest_extract_id, load_inputs_to_db, read_extract, read_manifest
from db.tx import bound

READ_ROLES = frozenset({Role.auditor, Role.supervisor, Role.oversight, Role.qa})
READ_ALL_ROLES = frozenset({Role.supervisor, Role.oversight, Role.qa})
DISPOSITION_ROLES = frozenset({Role.auditor, Role.supervisor})
VERIFY_ROLES = frozenset({Role.auditor, Role.supervisor, Role.qa})
EXPORT_ROLES = frozenset({Role.auditor, Role.supervisor, Role.qa})
REVIEW_NOTE_ROLES = frozenset({Role.supervisor, Role.qa})
NEEDS_INDEPENDENCE = {"detail": "Independence statement required"}
PARTIES_REQUIRED_RULES = frozenset({"VEND_EMP"})  # vendor-employee: say whom you checked
NOT_FOUND = {"detail": "Case not found"}
SOURCE_LOAD_LOCK_ID = 7262002  # serializes first-start source load + case seeding
LOG = logging.getLogger(__name__)
CASE_ID_RE = re.compile(r"^[0-9a-f]{64}$")
FIXED_TARGETS = frozenset({"cases", "users", "stats", "audit", "me", "model-calls"})  # non-case audit targets
SECURITY_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


def audit_target(case_id: str) -> str:
    """Audit target for a path id: the id itself only if it has the case-id format.

    Anything else (attacker-controlled, possibly unbounded) is recorded as a short hash.
    """
    if case_id in FIXED_TARGETS or CASE_ID_RE.fullmatch(case_id):
        return case_id
    return "invalid-id:" + hashlib.sha256(case_id.encode("utf-8", "replace")).hexdigest()[:16]


class AuditWriteError(RuntimeError):
    """The audit record for a state change could not be written; the change was vetoed."""


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _reject_nul(value: str) -> str:
    # Postgres jsonb/text cannot store NUL; refuse it at the edge (422).
    if "\x00" in value:
        raise ValueError("must not contain NUL characters")
    return value


class DispositionBody(BaseModel):
    state: CaseState
    reason: str

    _valid_reason = field_validator("reason")(validate_reason)


class ReferralBody(BaseModel):
    reason: str

    _valid_reason = field_validator("reason")(validate_reason)


class VerificationBody(BaseModel):
    verdict: Literal["agree", "disagree", "could_not_trace"]
    note: str = ""

    @model_validator(mode="after")
    def _note_rules(self):
        if not (self.verdict == "agree" and self.note == ""):
            validate_reason(self.note)
        return self


class WorkpaperBody(BaseModel):
    body_md: str

    _valid_body = field_validator("body_md")(
        lambda v: validate_reason(v, max_len=review.WORKPAPER_MAX))


class IndependenceBody(BaseModel):
    statement: str
    parties_checked: list[str] = Field(max_length=review.PARTIES_MAX)

    _valid_statement = field_validator("statement")(validate_reason)

    @field_validator("parties_checked")
    @classmethod
    def _valid_parties(cls, value: list[str]) -> list[str]:
        for party in value:
            validate_reason(party, max_len=200)
        return value


class ReviewNoteBody(BaseModel):
    body: str

    _valid_body = field_validator("body")(validate_reason)


class ResolutionBody(BaseModel):
    resolution: str

    _valid_resolution = field_validator("resolution")(validate_reason)


class AssignBody(BaseModel):
    assignee: str = Field(max_length=200)

    _no_nul = field_validator("assignee")(_reject_nul)


class NoteBody(BaseModel):
    text: str

    _valid_text = field_validator("text")(validate_reason)


def case_json(case: Case, *, detail: bool = False, evidence: EvidenceIndex | None = None) -> dict:
    f = case.finding
    body = {
        "case_id": case.case_id,
        "rule_id": f.rule_id,
        "rule_version": f.rule_version,
        "domain": f.domain,
        "entity_key": f.entity_key,
        "evidence_ids": list(f.evidence_ids),
        "amount_at_risk": str(f.amount_at_risk),  # Decimal as string; never float money
        "score": f.score,
        "reason": f.reason,
        "state": case.state.value,
        "assignees": sorted(case.assignees),
        "confirmed_by": case.confirmed_by,
        "referred_by": case.referred_by,
        "vendor_name": evidence.vendor_name(f.entity_key) if evidence is not None else None,
    }
    if detail:
        body["history"] = case.history
        body["notes"] = case.notes
        body["rule_parameters"] = dict(f.parameters)
    return body


def _can_read(p: Principal, case: Case) -> bool:
    if p.roles & READ_ALL_ROLES:
        return True
    return Role.auditor in p.roles and p.user_id in case.assignees


def _can_disposition(p: Principal, case: Case) -> bool:
    if Role.supervisor in p.roles:
        return True
    return Role.auditor in p.roles and p.user_id in case.assignees


def _path_target(request: Request) -> str:
    """The case id from the path, else the first path segment (a fixed literal or hashed)."""
    segment = request.url.path.strip("/").split("/", 1)[0] or "cases"
    return request.path_params.get("case_id", segment)


def _principal(request: Request) -> Principal:
    """Authenticate the bearer token; on failure audit ``auth_failed`` and answer 401.

    Also called from the validation-error handler, because FastAPI parses a malformed
    JSON body before dependencies run: an unauthenticated caller must still get 401.
    """
    verifier: TokenVerifier = request.app.state.verifier
    audit: AuditLog = request.app.state.audit
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    try:
        if scheme.lower() != "bearer" or not token.strip():
            raise AuthError("missing token")
        p = verifier.verify(token.strip())
    except AuthError as exc:
        mfa = isinstance(exc, MfaRequired)
        target = audit_target(_path_target(request))
        extra = {"reason": "mfa_required"} if mfa else {}
        audit.append("anonymous", "auth_failed", target, {"outcome": 401, **extra})
        raise HTTPException(
            status_code=401,
            detail="Not authenticated",
            headers={"WWW-Authenticate":
                     'Bearer error="insufficient_claims"' if mfa else "Bearer"},
        ) from None
    request.state.principal = p
    return p


Caller = Annotated[Principal, Depends(_principal)]


def _manifest_as_of(manifest: dict) -> date:
    """The manifest's date when it has one (``as_of`` or ``created_at``), else today."""
    for key in ("as_of", "created_at"):
        value = manifest.get(key)
        if isinstance(value, str):
            try:
                return date.fromisoformat(value[:10])
            except ValueError:
                continue
    return datetime.now(UTC).date()


def create_app(
    store: CaseStore,
    audit: AuditLog,
    verifier: TokenVerifier,
    *,
    evidence: EvidenceIndex | None = None,
    users: UserDirectory | None = None,
    pool=None,
    full_verify_seconds: float | None = None,
) -> FastAPI:
    """Build the API. The full audit-chain scan is off here by default (it runs in the agent
    worker or ``python -m db.verify_audit``, and ``audit.verify()`` reads its stored result).
    Pass ``full_verify_seconds`` > 0 to run it in-process
    from the ASGI lifespan. On shutdown the lifespan stops it and closes ``pool`` if given."""
    full_verify_seconds = full_verify_seconds or 0.0

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        stop_verify = (
            audit.start_periodic_verify(full_verify_seconds) if full_verify_seconds > 0 else None
        )
        try:
            yield
        finally:
            if stop_verify is not None:
                stop_verify()
            if pool is not None:
                pool.close()

    users = users if users is not None else UserDirectory({})
    app = FastAPI(title="State Audit Case API", docs_url=None, redoc_url=None, openapi_url=None,
                  lifespan=lifespan)
    app.state.verifier = verifier
    app.state.audit = audit

    web_origin = os.environ.get("WEB_ORIGIN", "").strip()
    if web_origin:
        if "*" in web_origin:
            raise ValueError("WEB_ORIGIN must be one explicit origin, not a wildcard")
        app.add_middleware(
            CORSMiddleware,
            allow_origins=[web_origin],
            allow_methods=["GET", "POST"],
            allow_headers=["Authorization", "Content-Type"],
            allow_credentials=False,
        )

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> dict[str, str]:
        # Liveness for the platform probe: no auth, no data, not audited.
        return {"status": "ok"}

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        for name, value in SECURITY_HEADERS.items():
            response.headers[name] = value
        return response

    def detail_json(case: Case) -> dict:
        body = case_json(case, detail=True, evidence=evidence)
        body["extract"] = (read_extract(pool, case.extract_id)
                           if pool is not None and case.extract_id else None)
        body.update(jsonable_encoder(review.review_state(store.pool, case.case_id)))
        return body

    def independent(p: Principal, case_id: str) -> bool:
        return review.has_independence(store.pool, case_id, p.user_id)

    def respond(p: Principal, action: str, target: str, status: int, body, **extra):
        audit.append(p.user_id, action, audit_target(target), {"outcome": status, **extra})
        return JSONResponse(status_code=status, content=body)

    def forbidden(p: Principal, action: str, target: str):
        return respond(p, action, target, 403, {"detail": "Forbidden"})

    def internal_error():
        # The audit write (or the store) failed: no state was changed. Nothing is audited
        # here because the audit log is what failed.
        LOG.exception("case change aborted; no state was changed")
        return JSONResponse(status_code=500,
                            content={"detail": "Internal error; no change was made"})

    def authorize_disposition(case: Case, p: Principal) -> None:
        """Re-run the read / disposition checks on the locked case (404, then 403)."""
        if not _can_read(p, case):
            raise NotPermitted(404)
        if not _can_disposition(p, case):
            raise NotPermitted(403)

    def denied(p: Principal, action: str, case_id: str, exc: NotPermitted):
        if exc.status == 404:
            return respond(p, action, case_id, 404, NOT_FOUND)
        return forbidden(p, action, case_id)

    def audit_change(p: Principal, action: str, target: str, **extra):
        """Store hook: writes the 200 record under the store lock, after the change is applied
        (the hook sees the pre-change snapshot; a failure rolls the change back).

        A callable extra is resolved against the locked case, so values that depend on
        current state are read inside the lock."""
        def hook(case: Case) -> None:
            try:
                resolved = {k: v(case) if callable(v) else v for k, v in extra.items()}
                audit.append(p.user_id, action, audit_target(target),
                             {"outcome": 200, "from_state": case.state.value, **resolved})
            except Exception as exc:  # any audit failure must veto the change
                raise AuditWriteError("audit write failed") from exc
        return hook

    @app.exception_handler(psycopg.errors.LockNotAvailable)
    @app.exception_handler(psycopg.errors.QueryCanceled)
    async def timed_out(request: Request, exc: Exception):
        # lock_timeout / statement_timeout fired in a mutation: it rolled back, nothing changed.
        return internal_error()

    @app.exception_handler(RequestValidationError)
    async def audited_validation_error(request: Request, exc: RequestValidationError):
        # FastAPI may reject a body (e.g. malformed JSON) before the auth dependency ran,
        # so authenticate here: no valid token -> 401 + auth_failed, regardless of body.
        p = getattr(request.state, "principal", None)
        if p is None:
            try:
                p = _principal(request)
            except HTTPException as e:
                return JSONResponse(status_code=e.status_code, content={"detail": e.detail},
                                    headers=e.headers)
        endpoint = request.scope.get("endpoint")
        action = endpoint.__name__ if endpoint is not None else "invalid_request"
        target = audit_target(_path_target(request))
        audit.append(p.user_id, action, target, {"outcome": 422})
        # Never echo the submitted value (FastAPI's default includes it as "input"): it may
        # hold characters that cannot be encoded in the response, and reasons are free text.
        errors = [{k: v for k, v in e.items() if k not in ("input", "ctx")}
                  for e in exc.errors()]
        return JSONResponse(status_code=422, content={"detail": jsonable_encoder(errors)})

    @app.get("/cases")
    def list_cases(p: Caller):
        if not p.roles & READ_ROLES:
            return forbidden(p, "list_cases", "cases")
        visible = [case_json(c, evidence=evidence) for c in store.list() if _can_read(p, c)]
        return respond(p, "list_cases", "cases", 200, visible, count=len(visible))

    @app.get("/cases/{case_id}")
    def read_case(case_id: str, p: Caller):
        if not p.roles & READ_ROLES:
            return forbidden(p, "read_case", case_id)
        case = store.get(case_id)
        if case is None or not _can_read(p, case):
            return respond(p, "read_case", case_id, 404, NOT_FOUND)
        return respond(p, "read_case", case_id, 200, detail_json(case))

    @app.post("/cases/{case_id}/disposition")
    def disposition(case_id: str, body: DispositionBody, p: Caller):
        if not p.roles & DISPOSITION_ROLES:
            return forbidden(p, "disposition", case_id)
        case = store.get(case_id)
        if case is None or not _can_read(p, case):
            return respond(p, "disposition", case_id, 404, NOT_FOUND)
        if not _can_disposition(p, case):
            return forbidden(p, "disposition", case_id)
        if not independent(p, case_id):
            return respond(p, "disposition", case_id, 409, NEEDS_INDEPENDENCE)
        moves = {"from_state": case.state.value, "to_state": body.state.value,
                 "reason": body.reason}
        try:
            updated = store.disposition(
                case_id, body.state, p.user_id, body.reason,
                audit=audit_change(p, "disposition", case_id, to_state=body.state.value,
                                   reason=body.reason, reason_sha256=_sha256(body.reason)),
                authorize=lambda locked: authorize_disposition(locked, p),
            )
        except NotPermitted as exc:
            return denied(p, "disposition", case_id, exc)
        except InvalidTransition:
            return respond(p, "disposition", case_id, 409,
                           {"detail": "Transition not allowed from the current state"}, **moves)
        except AuditWriteError:
            return internal_error()
        return JSONResponse(status_code=200, content=detail_json(updated))

    @app.get("/me")
    def read_me(p: Caller):
        return respond(p, "read_me", "me", 200, {
            "user_id": p.user_id,
            "display_name": users.display_name(p.user_id),
            "roles": sorted(str(r) for r in p.roles),
        })

    @app.get("/users")
    def list_users(p: Caller):
        if not p.roles & READ_ROLES:
            return forbidden(p, "list_users", "users")
        body = [{"user_id": u.user_id, "display_name": u.display_name,
                 "roles": sorted(u.roles)} for u in users.all()]
        return respond(p, "list_users", "users", 200, body, count=len(body))

    @app.post("/cases/{case_id}/assignment")
    def assignment(case_id: str, body: AssignBody, p: Caller):
        if Role.supervisor not in p.roles:
            return forbidden(p, "assignment", case_id)
        case = store.get(case_id)
        if case is None:
            return respond(p, "assignment", case_id, 404, NOT_FOUND)
        if body.assignee not in users.auditors():
            return respond(p, "assignment", case_id, 422, {"detail": "Unknown auditor"})
        try:
            updated = store.reassign(
                case_id, body.assignee, p.user_id,
                audit=audit_change(p, "assignment", case_id,
                                   **{"from": lambda c: sorted(c.assignees), "to": body.assignee}),
            )
        except AuditWriteError:
            return internal_error()
        return JSONResponse(status_code=200, content=detail_json(updated))

    @app.get("/stats")
    def read_stats(p: Caller):
        if not p.roles & READ_ROLES:
            return forbidden(p, "read_stats", "stats")
        visible = [c for c in store.list() if _can_read(p, c)]
        return respond(p, "read_stats", "stats", 200, compute_stats(visible, evidence),
                       count=len(visible))

    @app.get("/audit")
    def read_audit(
        p: Caller,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        before: Annotated[int | None, Query(ge=1)] = None,
        kind: Literal["all", "changes", "denied", "agent"] = "all",
    ):
        if not p.roles & READ_ALL_ROLES:
            return forbidden(p, "read_audit", "audit")
        records = audit.read(limit=limit, before=before, kind=kind)
        verified, reason = audit.status()
        return respond(p, "read_audit", "audit", 200,
                       {"records": records, "verified": verified, "reason": reason},
                       count=len(records))

    @app.get("/cases/{case_id}/evidence")
    def read_evidence(case_id: str, p: Caller):
        if not p.roles & READ_ROLES:
            return forbidden(p, "read_evidence", case_id)
        case = store.get(case_id)
        if case is None or not _can_read(p, case):
            return respond(p, "read_evidence", case_id, 404, NOT_FOUND)
        if evidence is None:
            return respond(p, "read_evidence", case_id, 503,
                           {"detail": "Evidence source not configured"})
        return respond(p, "read_evidence", case_id, 200, evidence.evidence(case.finding))

    @app.get("/cases/{case_id}/notes")
    def read_notes(case_id: str, p: Caller):
        if not p.roles & READ_ROLES:
            return forbidden(p, "read_notes", case_id)
        case = store.get(case_id)
        if case is None or not _can_read(p, case):
            return respond(p, "read_notes", case_id, 404, NOT_FOUND)
        return respond(p, "read_notes", case_id, 200, case.notes, count=len(case.notes))

    @app.post("/cases/{case_id}/notes")
    def add_note(case_id: str, body: NoteBody, p: Caller):
        if not p.roles & READ_ROLES:
            return forbidden(p, "add_note", case_id)
        case = store.get(case_id)
        if case is None or not _can_read(p, case):
            return respond(p, "add_note", case_id, 404, NOT_FOUND)
        if not _can_disposition(p, case):
            return forbidden(p, "add_note", case_id)
        text = body.text  # stored exactly as entered
        try:
            updated = store.add_note(
                case_id, p.user_id, text, audit=audit_change(p, "add_note", case_id, note=text),
                authorize=lambda locked: authorize_disposition(locked, p),
            )
        except NotPermitted as exc:
            return denied(p, "add_note", case_id, exc)
        except AuditWriteError:
            return internal_error()
        return JSONResponse(status_code=200, content=detail_json(updated))

    @app.post("/cases/{case_id}/referral")
    def referral(case_id: str, body: ReferralBody, p: Caller):
        if Role.supervisor not in p.roles:
            return forbidden(p, "referral", case_id)
        if store.get(case_id) is None:
            return respond(p, "referral", case_id, 404, NOT_FOUND)
        if not independent(p, case_id):
            return respond(p, "referral", case_id, 409, NEEDS_INDEPENDENCE)
        try:
            updated = store.approve_referral(
                case_id, p.user_id, body.reason,
                audit=audit_change(
                    p, "referral", case_id, reason=body.reason,
                    reason_sha256=_sha256(body.reason),
                    approval=lambda c: 1 if c.state is CaseState.confirmed else 2,
                    to_state=lambda c: (CaseState.referral_pending_second.value
                                        if c.state is CaseState.confirmed
                                        else CaseState.referral_approved.value)),
            )
        except NotPermitted as exc:
            return denied(p, "referral", case_id, exc)
        except ReviewNotesOpen:
            return respond(p, "referral", case_id, 409, {
                "detail": "Every review note on the case must be resolved before referral"})
        except InvalidTransition:
            return respond(p, "referral", case_id, 409, {
                "detail": "Referral needs a confirmed case awaiting approval"})
        except AuditWriteError:
            return internal_error()
        return JSONResponse(status_code=200, content=detail_json(updated))

    @app.post("/cases/{case_id}/independence")
    def record_independence(case_id: str, body: IndependenceBody, p: Caller):
        action = "record_independence"  # the success record is "independence_recorded"
        if not p.roles & (DISPOSITION_ROLES | {Role.qa}):
            return forbidden(p, action, case_id)
        case = store.get(case_id)
        if case is None or not (Role.qa in p.roles or _can_read(p, case)):
            return respond(p, action, case_id, 404, NOT_FOUND)
        if Role.qa not in p.roles and not _can_disposition(p, case):
            return forbidden(p, action, case_id)
        if case.finding.rule_id in PARTIES_REQUIRED_RULES and not body.parties_checked:
            return respond(p, action, case_id, 422, {
                "detail": "List the parties checked for this kind of case"})
        parties_json = json.dumps(body.parties_checked, ensure_ascii=False)
        try:
            with store.pool.connection() as conn, bound(conn):
                inserted = review.add_independence(
                    store.pool, case_id=case_id, user_id=p.user_id,
                    statement=body.statement, parties_checked=body.parties_checked)
                if inserted:
                    audit.append(p.user_id, "independence_recorded", audit_target(case_id),
                                 {"outcome": 200, "statement_sha256": _sha256(body.statement),
                                  "parties_sha256": _sha256(parties_json),
                                  "parties_count": len(body.parties_checked)})
        except Exception:  # noqa: BLE001 - row and audit record roll back together
            return internal_error()
        if not inserted:  # statements are append-only: one per user per case
            return respond(p, action, case_id, 409, {
                "detail": "Independence statement already recorded"})
        return JSONResponse(status_code=200, content=detail_json(store.get(case_id)))

    @app.post("/cases/{case_id}/review-notes")
    def add_review_note(case_id: str, body: ReviewNoteBody, p: Caller):
        action = "add_review_note"  # the success record is "review_note_added"
        if not p.roles & REVIEW_NOTE_ROLES:
            return forbidden(p, action, case_id)
        if store.get(case_id) is None:
            return respond(p, action, case_id, 404, NOT_FOUND)
        dossier = dossier_db.latest_dossier(pool, case_id) if pool is not None else None
        run_id = None if dossier is None else dossier["run_id"]

        def hook(case: Case, note_id: int) -> None:
            try:
                audit.append(p.user_id, "review_note_added", audit_target(case_id),
                             {"outcome": 200, "note_id": note_id, "run_id": run_id,
                              "body_sha256": _sha256(body.body)})
            except Exception as exc:
                raise AuditWriteError("audit write failed") from exc

        try:
            updated = store.add_review_note(case_id, p.user_id, body.body, run_id, audit=hook)
        except AuditWriteError:
            return internal_error()
        return JSONResponse(status_code=200, content=detail_json(updated))

    @app.post("/cases/{case_id}/review-notes/{note_id}/resolution")
    def resolve_review_note(case_id: str, note_id: int, body: ResolutionBody, p: Caller):
        action = "resolve_review_note"  # the success record is "review_note_resolved"
        if not p.roles & DISPOSITION_ROLES:
            return forbidden(p, action, case_id)
        case = store.get(case_id)
        if case is None or not _can_read(p, case):
            return respond(p, action, case_id, 404, NOT_FOUND)
        if not _can_disposition(p, case):
            return forbidden(p, action, case_id)
        if not independent(p, case_id):
            return respond(p, action, case_id, 409, NEEDS_INDEPENDENCE)
        try:
            updated = store.resolve_review_note(
                case_id, note_id, p.user_id, body.resolution,
                audit=audit_change(p, "review_note_resolved", case_id, note_id=note_id,
                                   resolution_sha256=_sha256(body.resolution)),
                authorize=lambda locked: authorize_disposition(locked, p),
            )
        except ReviewNoteNotFound:
            return respond(p, action, case_id, 404, {"detail": "Review note not found"},
                           note_id=note_id)
        except NotPermitted as exc:
            return denied(p, action, case_id, exc)
        except InvalidTransition:
            return respond(p, action, case_id, 409, {"detail": "Review note already resolved"},
                           note_id=note_id)
        except AuditWriteError:
            return internal_error()
        return JSONResponse(status_code=200, content=detail_json(updated))

    def no_pool(p: Principal, action: str, case_id: str):
        return respond(p, action, case_id, 503, {"detail": "Dossier service not configured"})

    @app.post("/cases/{case_id}/dossier/runs")
    def request_dossier_run(case_id: str, p: Caller):
        action = "request_dossier_run"  # the success record is "dossier_run_requested"
        if not p.roles & DISPOSITION_ROLES:
            return forbidden(p, action, case_id)
        case = store.get(case_id)
        if case is None or not _can_read(p, case):
            return respond(p, action, case_id, 404, NOT_FOUND)
        if not _can_disposition(p, case):
            return forbidden(p, action, case_id)
        if pool is None:
            return no_pool(p, action, case_id)
        if daily_tokens_used(pool, utc_today()) >= dossier_db.daily_cap():
            return respond(p, action, case_id, 429, {"detail": dossier_db.CAP_MESSAGE})
        run_id = str(uuid.uuid4())
        try:
            with pool.connection() as conn, bound(conn):
                job_id = enqueue(pool, "dossier", {"run_id": run_id}, case_id=case_id)
                conn.execute(
                    "INSERT INTO agent_runs (run_id, case_id, job_id, requested_by)"
                    " VALUES (%s, %s, %s, %s)",  # provenance is the worker's to record
                    (run_id, case_id, job_id, p.user_id))
                audit.append(p.user_id, "dossier_run_requested", audit_target(case_id),
                             {"outcome": 202, "run_id": run_id})
        except ActiveJobExists:
            return respond(p, action, case_id, 409, {
                "detail": "A dossier run is already in progress for this case"})
        except Exception:  # noqa: BLE001 - any failure rolls back run, job and audit together
            return internal_error()
        return JSONResponse(status_code=202, content={"run_id": run_id})

    @app.get("/cases/{case_id}/dossier")
    def read_dossier(case_id: str, p: Caller):
        if not p.roles & READ_ROLES:
            return forbidden(p, "read_dossier", case_id)
        case = store.get(case_id)
        if case is None or not _can_read(p, case):
            return respond(p, "read_dossier", case_id, 404, NOT_FOUND)
        if pool is None:
            return no_pool(p, "read_dossier", case_id)
        run = dossier_db.latest_run(pool, case_id)
        prov = None if run is None else run.pop("provenance", None)
        dossier = dossier_db.latest_dossier(pool, case_id)
        if dossier is not None:
            by_claim = review.verifications_by_claim(pool, dossier["run_id"])
            for section in dossier["sections"]:
                for claim in section.get("claims", []):
                    claim["verifications"] = by_claim.get(claim.get("id"), [])
        body = {"run": run, "dossier": dossier, "provenance": prov}
        return respond(p, "read_dossier", case_id, 200, jsonable_encoder(body))

    @app.post("/cases/{case_id}/dossier/claims/{claim_id}/verification")
    def verify_claim(case_id: str, claim_id: str, body: VerificationBody, p: Caller):
        action = "verify_claim"  # the success record is "claim_verified"
        if not p.roles & VERIFY_ROLES:
            return forbidden(p, action, case_id)
        case = store.get(case_id)
        # qa verifies any case (an independent second reviewer); others need case access.
        if case is None or not (Role.qa in p.roles or _can_read(p, case)):
            return respond(p, action, case_id, 404, NOT_FOUND)
        if Role.qa not in p.roles and not _can_disposition(p, case):
            return forbidden(p, action, case_id)
        if pool is None:
            return no_pool(p, action, case_id)
        dossier = dossier_db.latest_dossier(pool, case_id)
        if claim_id not in review.dossier_claim_ids(dossier):
            return respond(p, action, case_id, 404, {"detail": "Claim not found"})
        if not independent(p, case_id):
            return respond(p, action, case_id, 409, NEEDS_INDEPENDENCE)
        def hook(_case: Case) -> None:
            audit.append(p.user_id, "claim_verified", audit_target(case_id),
                         {"outcome": 200, "run_id": dossier["run_id"],
                          "claim_id": claim_id, "verdict": body.verdict,
                          "note_sha256": _sha256(body.note)})

        try:  # under the case row lock, serialised with referral approvals
            store.add_verification(
                case_id, run_id=dossier["run_id"], claim_id=claim_id, verifier=p.user_id,
                verdict=body.verdict, note=body.note, audit=hook)
        except NotPermitted:  # this user approved the referral: no longer independent of it
            return forbidden(p, action, case_id)
        except Exception:  # noqa: BLE001 - row and audit record roll back together
            return internal_error()
        return JSONResponse(status_code=200, content={
            "claim_id": claim_id, "verdict": body.verdict, "verifier": p.user_id})

    def _workpaper_access(p: Principal, action: str, case_id: str, roles):
        """(denial response, dossier): the denial is None when the caller may proceed."""
        if not p.roles & roles:
            return forbidden(p, action, case_id), None
        case = store.get(case_id)
        if case is None or not _can_read(p, case):
            return respond(p, action, case_id, 404, NOT_FOUND), None
        if roles is DISPOSITION_ROLES and not _can_disposition(p, case):
            return forbidden(p, action, case_id), None
        if pool is None:
            return no_pool(p, action, case_id), None
        dossier = dossier_db.latest_dossier(pool, case_id)
        if dossier is None:
            return respond(p, action, case_id, 404, {"detail": "No dossier for this case"}), None
        return None, dossier

    @app.post("/cases/{case_id}/dossier/workpaper")
    def edit_workpaper(case_id: str, body: WorkpaperBody, p: Caller):
        action = "edit_workpaper"  # the success record is "workpaper_edited"
        denied_response, dossier = _workpaper_access(p, action, case_id, DISPOSITION_ROLES)
        if denied_response is not None:
            return denied_response
        if not independent(p, case_id):
            return respond(p, action, case_id, 409, NEEDS_INDEPENDENCE)
        try:
            with pool.connection() as conn, bound(conn):
                review.add_workpaper_version(
                    pool, run_id=dossier["run_id"], case_id=case_id, author=p.user_id,
                    body_md=body.body_md)
                audit.append(p.user_id, "workpaper_edited", audit_target(case_id),
                             {"outcome": 200, "run_id": dossier["run_id"],
                              "body_sha256": _sha256(body.body_md)})
        except Exception:  # noqa: BLE001 - row and audit record roll back together
            return internal_error()
        view = review.workpaper_view(pool, dossier["run_id"], dossier["workpaper_md"])
        return JSONResponse(status_code=200, content=jsonable_encoder(view))

    @app.get("/cases/{case_id}/dossier/workpaper")
    def read_workpaper(case_id: str, p: Caller):
        denied_response, dossier = _workpaper_access(p, "read_workpaper", case_id, READ_ROLES)
        if denied_response is not None:
            return denied_response
        view = review.workpaper_view(pool, dossier["run_id"], dossier["workpaper_md"])
        return respond(p, "read_workpaper", case_id, 200, jsonable_encoder(view))

    @app.get("/cases/{case_id}/documents/{doc_id}")
    def read_document(case_id: str, doc_id: str, p: Caller):
        if not p.roles & READ_ROLES:
            return forbidden(p, "read_document", case_id)
        case = store.get(case_id)
        if case is None or not _can_read(p, case):
            return respond(p, "read_document", case_id, 404, NOT_FOUND)
        if pool is None:
            return no_pool(p, "read_document", case_id)
        not_found = {"detail": "Document not found"}
        if not dossier_db.DOC_ID_RE.fullmatch(doc_id):
            return respond(p, "read_document", case_id, 404, not_found)
        stored = dossier_db.case_document_path(pool, list(case.finding.evidence_ids), doc_id)
        file = dossier_db.safe_document_file(stored) if stored else None
        if file is None:
            return respond(p, "read_document", case_id, 404, not_found, doc_id=doc_id)
        data = file.read_bytes()
        audit.append(p.user_id, "read_document", audit_target(case_id),
                     {"outcome": 200, "doc_id": doc_id})
        return Response(content=data, media_type="application/pdf",
                        headers={"Content-Disposition": f'inline; filename="{doc_id}.pdf"'})

    @app.get("/cases/{case_id}/dossier/runs/{run_id}/steps")
    def read_run_steps(case_id: str, run_id: str, p: Caller):
        if not p.roles & READ_ALL_ROLES:
            return forbidden(p, "read_run_steps", case_id)
        if store.get(case_id) is None:
            return respond(p, "read_run_steps", case_id, 404, NOT_FOUND)
        if pool is None:
            return no_pool(p, "read_run_steps", case_id)
        try:
            run_uuid = str(uuid.UUID(run_id))
        except ValueError:
            return respond(p, "read_run_steps", case_id, 404, {"detail": "Run not found"})
        if not dossier_db.run_in_case(pool, case_id, run_uuid):
            return respond(p, "read_run_steps", case_id, 404, {"detail": "Run not found"})
        steps = dossier_db.run_steps(pool, run_uuid)
        return respond(p, "read_run_steps", case_id, 200, jsonable_encoder(steps),
                       run_id=run_uuid, count=len(steps))

    export.register(app, store=store, pool=pool, audit=audit, evidence=evidence, caller=Caller,
                    respond=respond, forbidden=forbidden, no_pool=no_pool,
                    internal_error=internal_error, roles=EXPORT_ROLES, can_read=_can_read,
                    not_found=NOT_FOUND, case_body=detail_json, audit_target=audit_target)
    settings_api.register(app, pool=pool, audit=audit, caller=Caller, respond=respond,
                          forbidden=forbidden, no_pool=no_pool, internal_error=internal_error)
    return app


def _assign_round_robin(case_ids: list[str], auditors: list[str]) -> dict[str, set[str]]:
    if not auditors:
        raise RuntimeError("DEV_USERS must include at least one user with the auditor role")
    return {cid: {auditors[i % len(auditors)]} for i, cid in enumerate(case_ids)}


def _newest_run(runs_dir: Path) -> Path:
    runs = [d for d in runs_dir.iterdir() if (d / "manifest.json").is_file()]
    if not runs:
        raise RuntimeError(f"no detection runs under {runs_dir}")
    return max(runs, key=lambda d: json.loads((d / "manifest.json").read_text())["started_at"])


def _load_dev_documents(pool) -> None:
    """Load invoice documents when ``documents`` is empty (caller holds the source-load lock).

    The directory is ``DEV_DOCS_DIR``, else ``out/docs`` when it holds an ``index.csv``.
    """
    from db.documents import load_documents

    with pool.connection() as conn:
        if conn.execute("SELECT count(*) AS n FROM documents").fetchone()["n"]:
            return
    docs_dir = os.environ.get("DEV_DOCS_DIR")
    if not docs_dir:
        if not (Path("out") / "docs" / "index.csv").exists():
            LOG.info("no invoice documents loaded: set DEV_DOCS_DIR or generate out/docs")
            return
        docs_dir = str(Path("out") / "docs")
    n = load_documents(pool, Path(docs_dir))
    LOG.info("loaded %d invoice documents from %s", n, docs_dir)


def dev_app() -> FastAPI:
    """Local development app: ``APP_ENV=dev uvicorn api.main:dev_app --factory``.

    Needs ``DATABASE_URL`` (dev Postgres) and ``DEV_JWT_PUBLIC_KEY`` (PEM). Startup
    migrates the database, then, under an advisory lock so several workers can start at
    once, loads ``DEV_INPUT_DIR`` (verified against the newest run's manifest) into the
    ``src_*`` tables if they are empty and seeds the cases that are absent, assigned
    round-robin to the auditors in ``DEV_USERS`` (JSON user directory; defaults to the
    four dev users from ``scripts.dev_tokens``). Refuses to start outside dev.
    """
    if os.environ.get("APP_ENV") != "dev":
        raise RuntimeError("dev_app() runs only with APP_ENV=dev")
    from api.evidence import InputMismatch
    from detection.run import read_findings
    from scripts.dev_tokens import DEV_USERS

    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        raise RuntimeError("DATABASE_URL must point at the dev Postgres database")
    public_key = os.environ.get("DEV_JWT_PUBLIC_KEY")
    if not public_key:
        raise RuntimeError("DEV_JWT_PUBLIC_KEY must hold the dev RSA public key (PEM)")
    users = UserDirectory.from_json(os.environ.get("DEV_USERS") or json.dumps(DEV_USERS))
    run_dir = _newest_run(Path("out") / "runs")
    findings = read_findings(run_dir)

    pool = make_pool(database_url)
    try:
        migrate(pool)
        with pool.connection() as lock_conn:
            lock_conn.execute("SELECT pg_advisory_lock(%s)", (SOURCE_LOAD_LOCK_ID,))
            try:
                stored = read_manifest(pool)
                run_manifest = json.loads((run_dir / "manifest.json").read_text())
                if stored is not None and stored.get("input_sha256") != run_manifest.get(
                        "input_sha256"):
                    raise RuntimeError(
                        "stored source data does not match the newest detection run: "
                        "run python -m db.reset (dev) or python -m db.load_inputs")
                if stored is None:
                    input_dir = os.environ.get("DEV_INPUT_DIR")
                    if not input_dir:
                        raise RuntimeError(
                            "DEV_INPUT_DIR must point at the CSVs the detection run used")
                    try:
                        load_inputs_to_db(
                            pool, Path(input_dir), run_manifest, source="synthetic dev",
                            as_of=_manifest_as_of(run_manifest),
                            loaded_by="system:dev-loader")
                    except InputMismatch as exc:
                        raise RuntimeError(
                            f"DEV_INPUT_DIR does not match the detection run: {exc}") from exc
                extract_id = latest_extract_id(pool)
                if extract_id is None:
                    raise RuntimeError(
                        "no data extract recorded: reload with python -m db.load_inputs "
                        "or reset the dev DB")
                _load_dev_documents(pool)
                store = CaseStore.from_findings(
                    pool, findings,
                    _assign_round_robin([f.finding_id for f in findings], users.auditors()),
                    extract_id=extract_id)
            finally:
                lock_conn.execute("SELECT pg_advisory_unlock(%s)", (SOURCE_LOAD_LOCK_ID,))
                lock_conn.commit()
        evidence = EvidenceIndex.from_db(pool)
        verifier = JwtVerifier(
            public_key,
            audience=os.environ.get("DEV_JWT_AUDIENCE", "api://state-audit-dev"),
            issuer=os.environ.get("DEV_JWT_ISSUER", "https://dev.local/issuer"),
        )
    except BaseException:
        pool.close()
        raise

    audit = AuditLog(pool)
    try:  # dev opt-in: run the scan in this process when the setting is present
        scan_seconds = audit_verify_seconds()
    except SettingMissing:
        scan_seconds = None
    return create_app(store, audit, verifier, evidence=evidence, users=users, pool=pool,
                      full_verify_seconds=scan_seconds)


_PROD_ENVS = {"pilot", "prod"}
_PROD_REQUIRED = ("DATABASE_URL", "ENTRA_TENANT_ID", "ENTRA_API_AUDIENCE", "WEB_ORIGIN",
                  "AUDIT_FULL_VERIFY_SECONDS", "USER_DIRECTORY_JSON")


def prod_app() -> FastAPI:
    """Pilot/production app: ``APP_ENV=pilot uvicorn api.main:prod_app --factory``.

    Fails closed: refuses to start with any ``DEV_*`` variable, an ``APP_ENV`` other than
    pilot/prod, a missing required variable, pending migrations or no data extract. It
    never migrates, seeds or loads files; tokens must be Entra ID tokens carrying ``mfa``.
    """
    env = os.environ.get("APP_ENV")
    if env not in _PROD_ENVS:
        raise RuntimeError(f"prod_app() requires APP_ENV=pilot or prod, got {env!r}")
    dev_vars = sorted(k for k in os.environ if k.startswith("DEV_"))
    if dev_vars:
        raise RuntimeError(f"refusing to start with dev settings present: {', '.join(dev_vars)}")
    missing = [n for n in _PROD_REQUIRED if not (os.environ.get(n) or "").strip()]
    if missing:
        raise RuntimeError(f"missing required settings: {', '.join(missing)}")
    try:
        audit_verify_seconds()  # validate only; the worker is the scanner
    except SettingMissing as exc:
        raise RuntimeError(str(exc)) from exc
    try:
        users = UserDirectory.from_json(os.environ["USER_DIRECTORY_JSON"])
    except ValueError as exc:
        raise RuntimeError(f"USER_DIRECTORY_JSON is invalid: {exc}") from exc
    tenant = os.environ["ENTRA_TENANT_ID"].strip()
    base = f"https://login.microsoftonline.com/{tenant}"

    pool = make_pool(os.environ["DATABASE_URL"])
    try:
        from db.roles import assert_runtime_role

        assert_runtime_role(pool, "app_runtime")
        from db.migrate import MIGRATIONS_DIR

        expected = {p.name.split("_", 1)[0] for p in MIGRATIONS_DIR.glob("*.sql")}
        with pool.connection() as conn:
            exists = conn.execute(
                "SELECT to_regclass('public.schema_migrations') AS t").fetchone()["t"]
            applied = ({r["version"] for r in conn.execute("SELECT version FROM schema_migrations")}
                       if exists else set())
        pending = sorted(expected - applied)
        if pending:
            raise RuntimeError(
                f"pending migrations: {', '.join(pending)}; run python -m db.migrate first")
        if latest_extract_id(pool) is None:
            raise RuntimeError("no data extract recorded: load the source data before starting")
        verifier = JwtVerifier(
            f"{base}/discovery/v2.0/keys",
            audience=os.environ["ENTRA_API_AUDIENCE"].strip(),
            issuer=f"{base}/v2.0",
            require_mfa=True,
        )
        evidence = EvidenceIndex.from_db(pool)
        return create_app(CaseStore(pool), AuditLog(pool), verifier, evidence=evidence,
                          users=users, pool=pool,
                          full_verify_seconds=None)  # the worker is the scanner
    except BaseException:
        pool.close()
        raise
