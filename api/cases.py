"""Case workflow over detection findings, with the two-person referral rule.

A case is one machine-flagged finding awaiting an auditor's verification. Allowed
transitions::

    open            -> confirmed | not_an_exception | needs_follow_up
    needs_follow_up -> confirmed | not_an_exception
    confirmed               -> referral_pending_second  (first supervisor approval)
    referral_pending_second -> referral_approved        (second, distinct supervisor approval)

Referral moves only via approve_referral. An approver may not be the one who confirmed the
case, may not have verified any of its claims, and may approve only once (403); no approval
is taken while a review note on the case is unresolved (409).

Everything else raises :class:`InvalidTransition`. Who may call what (roles,
assignment) is enforced by the API layer; this module enforces the state machine
and the two-person rule. Cases live in Postgres. Every mutation is one transaction
that locks the case row (``SELECT ... FOR UPDATE``), so concurrent changes to a case
(from any number of workers) are serialised and the loser re-validates against the
winner's state. All reads return fresh copies.

Mutations take an optional ``authorize`` callback, run on the *locked* case before
validation and the audit hook; it raises :class:`NotPermitted` to refuse (the transaction
rolls back), so a permission decision cannot go stale between a pre-lock read and the lock.

Mutations take an optional ``audit`` callback. It is called inside the transaction,
with the connection bound (``db.tx.bound``) so ``AuditLog.append`` joins it, after
the change is applied (still under the case row lock and the audit head lock), with a copy of
the case as it was before the change. If it raises, everything rolls back and the exception propagates, so a
state change and its audit record commit together or not at all.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum

from psycopg.types.json import Jsonb

from api import review
from db.tx import bound
from detection.models import Finding


class CaseState(StrEnum):
    open = "open"
    confirmed = "confirmed"
    not_an_exception = "not_an_exception"
    needs_follow_up = "needs_follow_up"
    referral_pending_second = "referral_pending_second"
    referral_approved = "referral_approved"


DISPOSITION_TRANSITIONS: dict[CaseState, frozenset[CaseState]] = {
    CaseState.open: frozenset(
        {CaseState.confirmed, CaseState.not_an_exception, CaseState.needs_follow_up}
    ),
    CaseState.needs_follow_up: frozenset({CaseState.confirmed, CaseState.not_an_exception}),
}


AuditHook = Callable[["Case"], None]
Authorize = Callable[["Case"], None]


class InvalidTransition(Exception):
    """The requested state change is not allowed from the case's current state."""


class ReviewNotesOpen(InvalidTransition):
    """A referral approval was refused because a review note on the case is unresolved."""


class ReviewNoteNotFound(KeyError):
    pass


class NotPermitted(Exception):
    """The caller may not act on the (locked) case; ``status`` is the HTTP status to answer."""

    def __init__(self, status: int) -> None:
        super().__init__(status)
        self.status = status


class CaseNotFound(KeyError):
    pass


@dataclass
class Case:
    case_id: str
    finding: Finding
    assignees: set[str]
    state: CaseState = CaseState.open
    confirmed_by: str | None = None
    referred_by: str | None = None
    history: list[dict] = field(default_factory=list)
    notes: list[dict] = field(default_factory=list)
    extract_id: str | None = None


def finding_to_json(f: Finding) -> dict:
    return {
        "rule_id": f.rule_id,
        "rule_version": f.rule_version,
        "domain": f.domain,
        "entity_key": f.entity_key,
        "evidence_ids": list(f.evidence_ids),
        "amount_at_risk": str(f.amount_at_risk),
        "reason": f.reason,
        "score": f.score,
        "parameters": dict(f.parameters),
    }


def finding_from_json(d: dict) -> Finding:
    return Finding(
        rule_id=d["rule_id"],
        rule_version=d["rule_version"],
        domain=d["domain"],
        entity_key=d["entity_key"],
        evidence_ids=tuple(d["evidence_ids"]),
        amount_at_risk=Decimal(d["amount_at_risk"]),
        reason=d["reason"],
        score=d["score"],
        parameters=dict(d.get("parameters") or {}),
    )


def _now() -> datetime:
    return datetime.now(UTC)


def _note_json(row: dict) -> dict:
    return {
        "author": row["author"],
        "created_at": row["created_at"].astimezone(UTC).isoformat(),
        "text": row["text"],
    }


def _case_from_rows(row: dict, assignees, history, notes) -> Case:
    return Case(
        case_id=row["case_id"],
        finding=finding_from_json(row["finding"]),
        assignees=set(assignees),
        state=CaseState(row["state"]),
        confirmed_by=row["confirmed_by"],
        referred_by=row["referred_by"],
        history=list(history),
        notes=list(notes),
        extract_id=None if row.get("extract_id") is None else str(row["extract_id"]),
    )


def _assign_round_robin(case_ids: list[str], auditors: list[str]) -> dict[str, set[str]]:
    if not auditors:
        raise RuntimeError("the user directory must include at least one user with the auditor role")
    return {cid: {auditors[i % len(auditors)]} for i, cid in enumerate(case_ids)}


LOCK_TIMEOUT = "5s"
STATEMENT_TIMEOUT = "15s"

class CaseStore:
    def __init__(self, pool) -> None:
        self._pool = pool

    @property
    def pool(self):
        return self._pool

    def seed(self, findings: Iterable[Finding], assignments: dict[str, set[str]],
             extract_id=None) -> int:
        """Insert cases whose id is absent; return how many were inserted.

        ``extract_id`` is the data extract the findings were detected from; it is required,
        so that every case traces to its source data."""
        if extract_id is None:
            raise ValueError("extract_id is required: every case must carry its data extract")
        by_id: dict[str, Finding] = {}
        for f in findings:
            if f.finding_id in by_id:
                raise ValueError(f"duplicate finding id {f.finding_id}")
            by_id[f.finding_id] = f
        unknown = set(assignments) - set(by_id)
        if unknown:
            raise ValueError(f"assignments reference unknown case ids: {sorted(unknown)}")
        inserted = 0
        with self._pool.connection() as conn:
            for case_id, f in by_id.items():  # dict keeps findings order -> seq order
                row = conn.execute(
                    "INSERT INTO cases (case_id, finding, state, extract_id) VALUES (%s, %s, %s, %s)"
                    " ON CONFLICT (case_id) DO NOTHING RETURNING case_id",
                    (case_id, Jsonb(finding_to_json(f)), CaseState.open.value, extract_id),
                ).fetchone()
                if row is None:
                    continue
                inserted += 1
                for user in sorted(assignments.get(case_id, ())):
                    conn.execute(
                        "INSERT INTO case_assignees (case_id, user_id) VALUES (%s, %s)",
                        (case_id, user),
                    )
        return inserted

    @classmethod
    def from_findings(
        cls, pool, findings: Iterable[Finding], assignments: dict[str, set[str]],
        extract_id=None,
    ) -> CaseStore:
        store = cls(pool)
        store.seed(findings, assignments, extract_id)
        return store

    @staticmethod
    def _load(conn, case_id: str | None = None, *, lock: bool = False,
              children: bool = True) -> list[Case]:
        """Load one case (or all) with assignees, history and notes in four queries.

        ``children=False`` skips history and notes (two queries), leaving them empty."""
        where, params = ("WHERE case_id = %s", (case_id,)) if case_id is not None else ("", ())
        suffix = " FOR UPDATE" if lock else ""
        rows = conn.execute(
            f"SELECT case_id, finding, state, confirmed_by, referred_by, extract_id FROM cases {where}"
            f" ORDER BY seq{suffix}",
            params,
        ).fetchall()
        if not rows:
            return []
        scope = "WHERE case_id = %s" if case_id is not None else ""
        assignees: dict[str, list[str]] = {}
        for r in conn.execute(
            f"SELECT case_id, user_id FROM case_assignees {scope} ORDER BY case_id, user_id", params
        ):
            assignees.setdefault(r["case_id"], []).append(r["user_id"])
        history: dict[str, list[dict]] = {}
        notes: dict[str, list[dict]] = {}
        if children:
            for r in conn.execute(
                f"SELECT case_id, entry FROM case_history {scope} ORDER BY id", params
            ):
                history.setdefault(r["case_id"], []).append(r["entry"])
            for r in conn.execute(
                f"SELECT case_id, author, created_at, text FROM case_notes {scope} ORDER BY id",
                params,
            ):
                notes.setdefault(r["case_id"], []).append(_note_json(r))
        return [
            _case_from_rows(
                r, assignees.get(r["case_id"], ()), history.get(r["case_id"], ()),
                notes.get(r["case_id"], ()),
            )
            for r in rows
        ]

    def get(self, case_id: str) -> Case | None:
        with self._pool.connection() as conn:
            found = self._load(conn, case_id)
        return found[0] if found else None

    def list(self) -> list[Case]:
        """All cases without history or notes (their lists are empty): the list and stats
        endpoints use neither, and loading them grows with every note written."""
        with self._pool.connection() as conn:
            return self._load(conn, children=False)

    def _mutate(
        self, case_id: str, audit: AuditHook | None, validate, apply,
        authorize: Authorize | None = None,
    ) -> Case:
        """One transaction: timeouts, lock, authorize, validate, apply, audit (joined), reload.

        The audit write comes after the change so the global ``audit_head`` row lock is taken
        last and held only for the audit insert and commit, not for the whole mutation. A
        failure anywhere (including the audit write) rolls the change back with it. ``apply``
        only writes rows; ``case`` stays the locked pre-change snapshot the hook reads."""
        with self._pool.connection() as conn:
            conn.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")
            conn.execute(f"SET LOCAL statement_timeout = '{STATEMENT_TIMEOUT}'")
            found = self._load(conn, case_id, lock=True)
            if not found:
                raise CaseNotFound(case_id)
            case = found[0]
            if authorize is not None:
                authorize(case)  # on the locked row; raises NotPermitted -> rollback
            validate(case)
            apply(conn, case)
            if audit is not None:
                with bound(conn):
                    audit(case)
            return self._load(conn, case_id)[0]

    @staticmethod
    def _record(conn, case: Case, actor: str, new: CaseState, reason: str, **cols) -> None:
        entry = {
            "ts": _now().isoformat(),
            "actor": actor,
            "from_state": case.state.value,
            "to_state": new.value,
            "reason": reason,
        }
        conn.execute(
            "INSERT INTO case_history (case_id, entry) VALUES (%s, %s)",
            (case.case_id, Jsonb(entry)),
        )
        conn.execute(
            "UPDATE cases SET state = %s, confirmed_by = COALESCE(%s, confirmed_by),"
            " referred_by = COALESCE(%s, referred_by) WHERE case_id = %s",
            (new.value, cols.get("confirmed_by"), cols.get("referred_by"), case.case_id),
        )

    def disposition(
        self,
        case_id: str,
        state: CaseState,
        actor: str,
        reason: str,
        audit: AuditHook | None = None,
        authorize: Authorize | None = None,
    ) -> Case:
        def validate(case: Case) -> None:
            if state not in DISPOSITION_TRANSITIONS.get(case.state, frozenset()):
                raise InvalidTransition(f"cannot move case from {case.state} to {state}")

        def apply(conn, case: Case) -> None:
            self._record(
                conn, case, actor, state, reason,
                confirmed_by=actor if state is CaseState.confirmed else None,
            )

        return self._mutate(case_id, audit, validate, apply, authorize)

    def approve_referral(
        self, case_id: str, approver: str, reason: str = "", audit: AuditHook | None = None,
        authorize: Authorize | None = None,
    ) -> Case:
        """One supervisor's approval: confirmed -> referral_pending_second -> referral_approved.

        Runs under the case row lock, so concurrent approvals are serialised: the second
        re-reads the state and the approvals the first committed."""
        def validate(case: Case) -> None:
            if case.state not in (CaseState.confirmed, CaseState.referral_pending_second):
                raise InvalidTransition("only confirmed cases can be referred")

        def apply(conn, case: Case) -> None:
            confirmed_it = approver == case.confirmed_by or any(
                h.get("to_state") == CaseState.confirmed.value and h.get("actor") == approver
                for h in case.history)
            if (confirmed_it or review.has_verified(conn, case_id, approver)
                    or review.has_approved(conn, case_id, approver)
                    or review.an_approver_verified(conn, case_id)):
                raise NotPermitted(403)
            if review.has_unresolved_notes(conn, case_id):
                raise ReviewNotesOpen("a review note on the case is unresolved")
            review.add_referral_approval(conn, case_id, approver)
            final = case.state is CaseState.referral_pending_second
            new = CaseState.referral_approved if final else CaseState.referral_pending_second
            self._record(conn, case, approver, new, reason,
                         referred_by=approver if final else None)

        return self._mutate(case_id, audit, validate, apply, authorize)

    def add_verification(
        self, case_id: str, *, run_id: str, claim_id: str, verifier: str, verdict: str,
        note: str, audit: AuditHook | None = None,
    ) -> Case:
        """A claim verification under the case row lock, so it is serialised with referral
        approvals: a user who approved the referral may not verify a claim (NotPermitted 403)."""
        def apply(conn, case: Case) -> None:
            if review.has_approved(conn, case_id, verifier):
                raise NotPermitted(403)
            with bound(conn):
                review.add_verification(None, run_id=run_id, case_id=case_id,
                                        claim_id=claim_id, verifier=verifier,
                                        verdict=verdict, note=note)

        return self._mutate(case_id, audit, lambda case: None, apply)

    def add_review_note(
        self, case_id: str, author: str, body: str, run_id: str | None,
        audit: Callable[[Case, int], None] | None = None, authorize: Authorize | None = None,
    ) -> Case:
        """Under the case row lock, so a note and a referral approval are serialised.

        ``audit`` is called with the locked case and the new note's id."""
        made: dict[str, int] = {}

        def apply(conn, case: Case) -> None:
            made["id"] = review.add_review_note(conn, case_id=case_id, run_id=run_id,
                                                author=author, body=body)

        hook = None if audit is None else (lambda case: audit(case, made["id"]))
        return self._mutate(case_id, hook, lambda case: None, apply, authorize)

    def resolve_review_note(
        self, case_id: str, note_id: int, actor: str, resolution: str,
        audit: AuditHook | None = None, authorize: Authorize | None = None,
    ) -> Case:
        """Raises ReviewNoteNotFound for a note not on this case, NotPermitted(403) when the
        actor wrote it, and InvalidTransition when it is already resolved."""
        def apply(conn, case: Case) -> None:
            note = review.lock_review_note(conn, case_id, note_id)
            if note is None:
                raise ReviewNoteNotFound(note_id)
            if note["author"] == actor:
                raise NotPermitted(403)
            if note["resolution"] is not None:
                raise InvalidTransition("review note already resolved")
            review.resolve_review_note(conn, note_id=note_id, resolution=resolution,
                                       resolved_by=actor)

        return self._mutate(case_id, audit, lambda case: None, apply, authorize)

    def add_note(
        self, case_id: str, author: str, text: str, audit: AuditHook | None = None,
        authorize: Authorize | None = None,
    ) -> Case:
        def apply(conn, case: Case) -> None:
            conn.execute(
                "INSERT INTO case_notes (case_id, author, created_at, text)"
                " VALUES (%s, %s, %s, %s)",
                (case_id, author, _now(), text),
            )

        return self._mutate(case_id, audit, lambda case: None, apply, authorize)

    def reassign(
        self, case_id: str, assignee: str, actor: str, audit: AuditHook | None = None,
        authorize: Authorize | None = None,
    ) -> Case:
        def apply(conn, case: Case) -> None:
            entry = {
                "ts": _now().isoformat(),
                "actor": actor,
                "event": "assignment",
                "from": sorted(case.assignees),
                "to": assignee,
            }
            conn.execute(
                "INSERT INTO case_history (case_id, entry) VALUES (%s, %s)",
                (case_id, Jsonb(entry)),
            )
            conn.execute("DELETE FROM case_assignees WHERE case_id = %s", (case_id,))
            conn.execute(
                "INSERT INTO case_assignees (case_id, user_id) VALUES (%s, %s)",
                (case_id, assignee),
            )

        return self._mutate(case_id, audit, lambda case: None, apply, authorize)
