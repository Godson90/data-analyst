"""Locust scenario for the case API: 300 users, ~78% reads / 15% writes / 5% dossier runs
(see README). Task weights are per role (``CaseUser.WEIGHTS``).

Environment:
  LOADTEST_DEV_DIR       directory with tokens.json and users.json (python -m scripts.dev_tokens)
  LOADTEST_REQUESTS_FILE where to write the audited-request total at test stop
                         (default out/loadtest/requests.json)

Every authenticated request the API answers below 500 appends exactly one audit row (reads,
403/404 denials, 409 and 422 included), so ``audited_requests`` counts every request that
got a response with status < 500. ``python -m loadtest.check`` compares it to the real row
count.
"""

from __future__ import annotations

import itertools
import json
import os
import random
import threading
from pathlib import Path
from typing import ClassVar

from locust import HttpUser, between, events, task

DEV_DIR = Path(os.environ.get("LOADTEST_DEV_DIR", "out/dev"))
REQUESTS_FILE = Path(os.environ.get("LOADTEST_REQUESTS_FILE", "out/loadtest/requests.json"))

_lock = threading.Lock()
_counts = {"audited_requests": 0, "no_response": 0, "expected_409": 0, "stale_case_access": 0,
           "reassignments": 0, "dispositions_ok": 0, "dossier_202": 0, "dossier_409": 0,
           "dossier_429": 0, "referrals_ok": 0, "referral_409": 0, "referral_403": 0,
           "independence_ok": 0}
# Valid next dispositions by current case state (api.cases.DISPOSITION_TRANSITIONS).
_NEXT_DISPOSITIONS = {
    "open": ["confirmed", "not_an_exception", "needs_follow_up"],
    "needs_follow_up": ["confirmed", "not_an_exception"],
}
_identities: itertools.cycle | None = None


def _bump(key: str, n: int = 1) -> None:
    with _lock:
        _counts[key] += n


def _next_identity() -> tuple[str, str, list[str]]:
    global _identities
    with _lock:
        if _identities is None:
            tokens = json.loads((DEV_DIR / "tokens.json").read_text())
            users = json.loads((DEV_DIR / "users.json").read_text())
            _identities = itertools.cycle(
                [(uid, tokens[uid], users[uid]["roles"]) for uid in sorted(users)]
            )
        return next(_identities)


@events.request.add_listener
def _count_request(response=None, exception=None, **_kw) -> None:
    status = getattr(response, "status_code", 0) or 0
    if 100 <= status < 500:
        _bump("audited_requests")
    elif status == 0:
        _bump("no_response")


@events.test_stop.add_listener
def _write_totals(environment, **_kw) -> None:
    REQUESTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    with _lock:
        REQUESTS_FILE.write_text(json.dumps(_counts, indent=2) + "\n")
        # Each reassignment can strand at most one auditor's copy of a case, so more stale
        # accesses than reassignments means 403/404s are hiding a real authorization bug.
        if _counts["stale_case_access"] > _counts["reassignments"]:
            print(f"FAIL: stale_case_access {_counts['stale_case_access']} exceeds "
                  f"reassignments {_counts['reassignments']}")
            environment.process_exit_code = 1


class CaseUser(HttpUser):
    wait_time = between(1, 3)

    def on_start(self) -> None:
        self.user_id, token, roles = _next_identity()
        self.role = roles[0]
        self.headers = {"Authorization": f"Bearer {token}"}
        self.case_ids: list[str] = []
        self.terminal: set[str] = set()  # cases this user knows can take no more dispositions
        self.independent: set[str] = set()  # cases this user recorded independence on
        self.auditors: list[str] = []
        self._refresh_cases(name="/cases")
        if self.role == "supervisor":
            self._load_auditors()

    # -- helpers -----------------------------------------------------------------------
    def _load_auditors(self) -> None:
        with self.client.get("/users", headers=self.headers, catch_response=True) as r:
            if r.status_code == 200:
                self.auditors = [u["user_id"] for u in r.json() if "auditor" in u["roles"]]
                r.success()
            else:
                r.failure(f"/users -> {r.status_code}")

    def _refresh_cases(self, name: str = "/cases") -> None:
        with self.client.get("/cases", headers=self.headers, name=name,
                             catch_response=True) as r:
            if r.status_code == 200:
                self.case_ids = [c["case_id"] for c in r.json()]
                r.success()
            else:
                r.failure(f"/cases -> {r.status_code}")

    def _case_request(self, method: str, suffix: str, name: str, **kw) -> None:
        """Request on one of the user's cases. 409 is expected contention (success); an
        auditor losing a case to a reassignment gets 403/404 and refreshes its list."""
        if not self.case_ids:
            self._read_stats()
            return
        case_id = random.choice(self.case_ids)
        with self.client.request(method, f"/cases/{case_id}{suffix}", headers=self.headers,
                                 name=name, catch_response=True, **kw) as r:
            code = r.status_code
            if 200 <= code < 300:
                if name.endswith("/assignment"):
                    _bump("reassignments")
                elif name.endswith("/dossier/runs"):
                    _bump("dossier_202")
                r.success()
            elif code in (409, 429) and name.endswith("/dossier/runs"):
                # 409: a run is already active for the case; 429: the daily token cap is hit.
                # Both are expected, audited outcomes of the endpoint.
                _bump("dossier_409" if code == 409 else "dossier_429")
                r.success()
            elif code == 409 and name.endswith("/disposition"):
                _bump("expected_409")
                r.success()
            elif code in (403, 404) and self.role == "auditor":
                _bump("stale_case_access")
                self.case_ids.remove(case_id)
                r.success()
            else:
                r.failure(f"{name} -> {code}")

    def _read_stats(self) -> None:
        self.client.get("/stats", headers=self.headers, name="/stats")

    # -- task mix ----------------------------------------------------------------------
    # One dispatcher with per-role weights (percent of that role's tasks). 300 users are
    # about 80% auditors, 13% supervisors, 7% oversight, so the weights are set so the whole
    # run lands near 78% reads / 15% writes / 5% dossier run requests. Oversight is read-only.
    # A task a user cannot do (no case, every case final) becomes a note, never a /stats read,
    # so the write share does not collapse. The realised mix is computed from the Locust stats.
    WEIGHTS: ClassVar[dict[str, dict[str, float]]] = {
        "auditor": {"list_cases": 24, "read_case": 24, "read_evidence": 14, "stats": 10,
                    "read_dossier": 5, "add_note": 11, "disposition": 5.5,
                    "request_dossier": 5.5},
        "supervisor": {"list_cases": 24, "read_case": 23, "read_evidence": 12, "stats": 8,
                       "audit_changes": 4, "read_dossier": 6, "add_note": 3.5,
                       "disposition": 2, "reassign": 1.5, "referral": 10,
                       "request_dossier": 5.5},
        "oversight": {"list_cases": 26, "read_case": 26, "read_evidence": 15, "stats": 11,
                      "audit_changes": 5, "read_dossier": 5},
    }

    @task
    def act(self) -> None:
        weights = self.WEIGHTS.get(self.role) or self.WEIGHTS["oversight"]
        name = random.choices(list(weights), weights=list(weights.values()))[0]
        getattr(self, name)()

    # -- reads -------------------------------------------------------------------------
    def list_cases(self) -> None:
        self._refresh_cases()

    def read_case(self) -> None:
        self._case_request("GET", "", "/cases/{id}")

    def read_evidence(self) -> None:
        self._case_request("GET", "/evidence", "/cases/{id}/evidence")

    def stats(self) -> None:
        self._read_stats()

    def audit_changes(self) -> None:
        if self.role == "auditor":  # auditors may not read the audit log
            self._read_stats()
            return
        self.client.get("/audit?kind=changes", headers=self.headers, name="/audit?kind=changes")

    def read_dossier(self) -> None:
        self._case_request("GET", "/dossier", "/cases/{id}/dossier")

    # -- writes ------------------------------------------------------------------------
    def add_note(self) -> None:
        if self.role == "oversight":  # read-only role
            self._read_stats()
            return
        self._case_request("POST", "/notes", "/cases/{id}/notes",
                           json={"text": f"load test note {random.randrange(10**9)}"})

    def disposition(self) -> None:
        """Read the case state first, then choose a valid next disposition. A 409 can then
        only come from a true race with another user."""
        candidates = [c for c in self.case_ids if c not in self.terminal]
        if not candidates:  # every case this user can see is already final
            self.add_note()
            return
        case_id = random.choice(candidates)
        with self.client.get(f"/cases/{case_id}", headers=self.headers, name="/cases/{id}",
                             catch_response=True) as r:
            if r.status_code != 200:
                if r.status_code in (403, 404) and self.role == "auditor":
                    _bump("stale_case_access")
                    self.case_ids.remove(case_id)
                    r.success()
                else:
                    r.failure(f"/cases/{{id}} -> {r.status_code}")
                return
            state = r.json()["state"]
            r.success()
        options = _NEXT_DISPOSITIONS.get(state)
        if not options:
            self.terminal.add(case_id)
            self.add_note()
            return
        if not self._ensure_independent(case_id):
            return
        target = random.choice(options)
        with self.client.post(f"/cases/{case_id}/disposition", headers=self.headers,
                              name="/cases/{id}/disposition", catch_response=True,
                              json={"state": target, "reason": "load test"}) as r:
            code = r.status_code
            if code == 200:
                _bump("dispositions_ok")
                if target != "needs_follow_up":
                    self.terminal.add(case_id)
                r.success()
            elif code == 409:  # lost a real race with another user
                _bump("expected_409")
                self.terminal.add(case_id)
                r.success()
            elif code in (403, 404) and self.role == "auditor":
                _bump("stale_case_access")
                self.case_ids.remove(case_id)
                r.success()
            else:
                r.failure(f"/cases/{{id}}/disposition -> {code}")

    def _ensure_independent(self, case_id: str) -> bool:
        """Record this user's independence statement on the case once (required before a
        disposition or a referral approval). 409 means it is already recorded (e.g. by an earlier run)."""
        if case_id in self.independent:
            return True
        with self.client.post(f"/cases/{case_id}/independence", headers=self.headers,
                              name="/cases/{id}/independence", catch_response=True,
                              json={"statement": "load test: no conflict",
                                    "parties_checked": ["load test vendor"]}) as r:
            if r.status_code in (200, 409):
                if r.status_code == 200:
                    _bump("independence_ok")
                self.independent.add(case_id)
                r.success()
                return True
            if r.status_code in (403, 404) and self.role == "auditor":
                _bump("stale_case_access")
                self.case_ids.remove(case_id)
                r.success()
            else:
                r.failure(f"/cases/{{id}}/independence -> {r.status_code}")
            return False

    def reassign(self) -> None:
        if self.role != "supervisor" or not self.auditors:
            self.add_note()
            return
        self._case_request("POST", "/assignment", "/cases/{id}/assignment",
                           json={"assignee": random.choice(self.auditors)})

    def referral(self) -> None:
        """One supervisor approval on a case (two distinct supervisors are needed: the first
        moves it to referral_pending_second, the second to referral_approved; both are 200).
        409 is expected when the case is not awaiting referral or has an unresolved review
        note; 403 when this supervisor confirmed it, verified a claim on it or already
        approved it."""
        if self.role != "supervisor" or not self.case_ids:
            self.add_note()
            return
        case_id = random.choice(self.case_ids)
        if not self._ensure_independent(case_id):  # approving also needs independence
            return
        with self.client.post(f"/cases/{case_id}/referral", headers=self.headers,
                              json={"reason": "load test"},
                              name="/cases/{id}/referral", catch_response=True) as r:
            if r.status_code == 200:
                _bump("referrals_ok")
                r.success()
            elif r.status_code == 409:
                _bump("referral_409")
                r.success()
            elif r.status_code == 403:
                _bump("referral_403")
                r.success()
            else:
                r.failure(f"/cases/{{id}}/referral -> {r.status_code}")

    # -- dossier runs ------------------------------------------------------------------
    def request_dossier(self) -> None:
        if self.role not in ("auditor", "supervisor"):
            self._read_stats()
            return
        self._case_request("POST", "/dossier/runs", "/cases/{id}/dossier/runs")
