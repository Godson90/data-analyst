"""Case workflow over detection findings, with the two-person referral rule.

A case is one machine-flagged finding awaiting an auditor's verification. Allowed
transitions::

    open            -> confirmed | not_an_exception | needs_follow_up
    needs_follow_up -> confirmed | not_an_exception
    confirmed       -> referral_approved   (via approve_referral only; approver != confirmed_by)

Everything else raises :class:`InvalidTransition`. Who may call what (roles,
assignment) is enforced by the API layer; this module enforces the state machine
and the two-person rule. All reads return copies and all mutations happen under
one lock, so the store is safe to share between request threads.

Mutations take an optional ``audit`` callback. It is called under the lock after the
transition is validated and before anything changes, with a copy of the case as it
is now. If it raises, the case is left untouched and the exception propagates, so a
state change never happens without its audit record, and records of successful
changes are written in the order the changes are applied.
"""

from __future__ import annotations

import copy
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum

from detection.models import Finding


class CaseState(StrEnum):
    open = "open"
    confirmed = "confirmed"
    not_an_exception = "not_an_exception"
    needs_follow_up = "needs_follow_up"
    referral_approved = "referral_approved"


DISPOSITION_TRANSITIONS: dict[CaseState, frozenset[CaseState]] = {
    CaseState.open: frozenset(
        {CaseState.confirmed, CaseState.not_an_exception, CaseState.needs_follow_up}
    ),
    CaseState.needs_follow_up: frozenset({CaseState.confirmed, CaseState.not_an_exception}),
}


AuditHook = Callable[["Case"], None]


class InvalidTransition(Exception):
    """The requested state change is not allowed from the case's current state."""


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


class CaseStore:
    def __init__(self, cases: dict[str, Case]) -> None:
        self._cases = cases
        self._lock = threading.Lock()

    @classmethod
    def from_findings(
        cls, findings: Iterable[Finding], assignments: dict[str, set[str]]
    ) -> CaseStore:
        cases: dict[str, Case] = {}
        for f in findings:
            if f.finding_id in cases:
                raise ValueError(f"duplicate finding id {f.finding_id}")
            cases[f.finding_id] = Case(case_id=f.finding_id, finding=f, assignees=set())
        unknown = set(assignments) - set(cases)
        if unknown:
            raise ValueError(f"assignments reference unknown case ids: {sorted(unknown)}")
        for case_id, users in assignments.items():
            cases[case_id].assignees = set(users)
        return cls(cases)

    def get(self, case_id: str) -> Case | None:
        with self._lock:
            case = self._cases.get(case_id)
            return copy.deepcopy(case) if case is not None else None

    def list(self) -> list[Case]:
        with self._lock:
            return [copy.deepcopy(c) for c in self._cases.values()]

    def _record(self, case: Case, actor: str, new: CaseState, reason: str) -> None:
        case.history.append(
            {
                "ts": datetime.now(UTC).isoformat(),
                "actor": actor,
                "from_state": case.state.value,
                "to_state": new.value,
                "reason": reason,
            }
        )
        case.state = new

    def disposition(
        self,
        case_id: str,
        state: CaseState,
        actor: str,
        reason: str,
        audit: AuditHook | None = None,
    ) -> Case:
        with self._lock:
            case = self._cases.get(case_id)
            if case is None:
                raise CaseNotFound(case_id)
            if state not in DISPOSITION_TRANSITIONS.get(case.state, frozenset()):
                raise InvalidTransition(f"cannot move case from {case.state} to {state}")
            if audit is not None:
                audit(copy.deepcopy(case))
            self._record(case, actor, state, reason)
            if state is CaseState.confirmed:
                case.confirmed_by = actor
            return copy.deepcopy(case)

    def approve_referral(
        self, case_id: str, approver: str, audit: AuditHook | None = None
    ) -> Case:
        with self._lock:
            case = self._cases.get(case_id)
            if case is None:
                raise CaseNotFound(case_id)
            if case.state is not CaseState.confirmed:
                raise InvalidTransition("only confirmed cases can be referred")
            if case.confirmed_by is None or approver == case.confirmed_by:
                raise InvalidTransition(
                    "referral must be approved by someone other than the confirming auditor"
                )
            if audit is not None:
                audit(copy.deepcopy(case))
            self._record(case, approver, CaseState.referral_approved, "")
            case.referred_by = approver
            return copy.deepcopy(case)

    def add_note(
        self, case_id: str, author: str, text: str, audit: AuditHook | None = None
    ) -> Case:
        with self._lock:
            case = self._cases.get(case_id)
            if case is None:
                raise CaseNotFound(case_id)
            if audit is not None:
                audit(copy.deepcopy(case))
            case.notes.append(
                {"author": author, "created_at": datetime.now(UTC).isoformat(), "text": text}
            )
            return copy.deepcopy(case)

    def reassign(
        self, case_id: str, assignee: str, actor: str, audit: AuditHook | None = None
    ) -> Case:
        with self._lock:
            case = self._cases.get(case_id)
            if case is None:
                raise CaseNotFound(case_id)
            if audit is not None:
                audit(copy.deepcopy(case))
            case.history.append(
                {
                    "ts": datetime.now(UTC).isoformat(),
                    "actor": actor,
                    "event": "assignment",
                    "from": sorted(case.assignees),
                    "to": assignee,
                }
            )
            case.assignees = {assignee}
            return copy.deepcopy(case)
