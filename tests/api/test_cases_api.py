import contextlib
import hashlib
import json
import threading
from collections import Counter
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.audit import AuditLog
from api.cases import (
    Case,
    CaseState,
    CaseStore,
    InvalidTransition,
    NotPermitted,
    finding_from_json,
    finding_to_json,
)
from api.main import create_app, dev_app
from tests.extracts import make_extract

pytestmark = pytest.mark.usefixtures("independent")  # see conftest

REF = {"reason": "Approved for referral"}

# --- CaseStore unit tests ---------------------------------------------------------------


def test_store_builds_cases_from_findings(store, findings, case_ids):
    case = store.get(case_ids["a1"])
    assert isinstance(case, Case)
    assert case.finding == findings[0]
    assert case.state is CaseState.open and case.confirmed_by is None
    assert case.assignees == {"auditor-1"}


def test_store_rejects_assignment_for_unknown_case(clean_db, findings):
    with pytest.raises(ValueError):
        CaseStore.from_findings(clean_db, findings, {"no-such-case": {"auditor-1"}},
                                make_extract(clean_db))


def test_finding_json_round_trip_preserves_id(findings):
    for f in findings:
        back = finding_from_json(finding_to_json(f))
        assert back == f and back.finding_id == f.finding_id


def test_seed_skips_existing_cases(clean_db, findings, case_ids):
    store = CaseStore(clean_db)
    assignments = {case_ids["a1"]: {"auditor-1"}}
    ex = make_extract(clean_db)
    assert store.seed(findings, assignments, ex) == 3
    store.disposition(case_ids["a1"], CaseState.confirmed, "auditor-1", "ok")
    assert store.seed(findings, assignments, ex) == 0
    case = store.get(case_ids["a1"])
    assert case.state is CaseState.confirmed and len(case.history) == 1
    assert case.assignees == {"auditor-1"}


def test_concurrent_dispositions_one_wins(store, audit, case_ids):
    barrier = threading.Barrier(2)
    outcomes: list = []

    def hook(c):
        audit.append("auditor-1", "disposition", c.case_id, {"outcome": 200})

    def run(state, reason):
        barrier.wait()
        try:
            store.disposition(case_ids["a1"], state, "auditor-1", reason, audit=hook)
            outcomes.append("ok")
        except InvalidTransition:
            outcomes.append("invalid")

    threads = [
        threading.Thread(target=run, args=(CaseState.confirmed, "ok")),
        threading.Thread(target=run, args=(CaseState.not_an_exception, "dup")),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(outcomes) == ["invalid", "ok"]
    assert len(audit.read(kind="all")) == 1
    assert len(store.get(case_ids["a1"]).history) == 1


def test_audit_failure_rolls_back_change(store, audit, verifier, auth, case_ids, monkeypatch):
    monkeypatch.delenv("WEB_ORIGIN", raising=False)
    real = AuditLog.append

    def flaky(self, actor, action, target, detail):
        if action == "disposition":
            raise OSError("disk full")
        return real(self, actor, action, target, detail)

    monkeypatch.setattr(AuditLog, "append", flaky)
    c = TestClient(create_app(store, audit, verifier), raise_server_exceptions=False)
    r = c.post(f"/cases/{case_ids['a1']}/disposition", headers=auth("auditor-1", "auditor"),
               json={"state": "confirmed", "reason": "ok"})
    assert r.status_code == 500
    assert r.json() == {"detail": "Internal error; no change was made"}
    case = store.get(case_ids["a1"])
    assert case.state is CaseState.open and case.history == []
    assert [x for x in audit.read(kind="all") if x["action"] == "disposition"] == []


def test_nul_in_body_is_422(client, auth, case_ids):
    h = auth("auditor-1", "auditor")
    r = client.post(f"/cases/{case_ids['a1']}/notes", json={"text": "a\u0000b"}, headers=h)
    assert r.status_code == 422
    r = client.post(f"/cases/{case_ids['a1']}/disposition", headers=h,
                    json={"state": "confirmed", "reason": "x\u0000"})
    assert r.status_code == 422
    r = client.post(f"/cases/{case_ids['a1']}/assignment", headers=auth("sup-1", "supervisor"),
                    json={"assignee": "u\u0000"})
    assert r.status_code == 422


def test_list_preserves_seed_order(clean_db, findings, auth, verifier, audit, monkeypatch):
    monkeypatch.delenv("WEB_ORIGIN", raising=False)
    rev = list(reversed(findings))
    store = CaseStore.from_findings(clean_db, rev, {}, make_extract(clean_db))
    expected = [f.finding_id for f in rev]
    assert [c.case_id for c in store.list()] == expected
    c = TestClient(create_app(store, audit, verifier))
    r = c.get("/cases", headers=auth("sup-1", "supervisor"))
    assert [x["case_id"] for x in r.json()] == expected


def test_store_get_returns_copy(store, case_ids):
    store.get(case_ids["a1"]).assignees.add("intruder")
    assert store.get(case_ids["a1"]).assignees == {"auditor-1"}


@pytest.mark.parametrize(
    "path",
    [
        [CaseState.confirmed],
        [CaseState.not_an_exception],
        [CaseState.needs_follow_up],
        [CaseState.needs_follow_up, CaseState.confirmed],
        [CaseState.needs_follow_up, CaseState.not_an_exception],
    ],
)
def test_allowed_transitions(store, case_ids, path):
    for state in path:
        store.disposition(case_ids["a1"], state, "auditor-1", "checked")
    assert store.get(case_ids["a1"]).state is path[-1]


@pytest.mark.parametrize(
    "path",
    [
        [CaseState.open],
        [CaseState.referral_approved],
        [CaseState.confirmed, CaseState.not_an_exception],
        [CaseState.not_an_exception, CaseState.confirmed],
        [CaseState.needs_follow_up, CaseState.needs_follow_up],
    ],
)
def test_invalid_transitions(store, case_ids, path):
    with pytest.raises(InvalidTransition):
        for state in path:
            store.disposition(case_ids["a1"], state, "auditor-1", "checked")


def test_store_two_person_rule(store, case_ids):
    store.disposition(case_ids["a1"], CaseState.confirmed, "sup-1", "ok")
    assert store.get(case_ids["a1"]).confirmed_by == "sup-1"
    with pytest.raises(NotPermitted):
        store.approve_referral(case_ids["a1"], "sup-1")
    case = store.approve_referral(case_ids["a1"], "sup-2")
    assert case.state is CaseState.referral_pending_second and case.referred_by is None
    case = store.approve_referral(case_ids["a1"], "sup-3")
    assert case.state is CaseState.referral_approved and case.referred_by == "sup-3"
    assert [h["to_state"] for h in case.history] == [
        "confirmed", "referral_pending_second", "referral_approved"]


# --- API: visibility ----------------------------------------------------------------------


def test_auditor_sees_only_assigned(client, auth, case_ids):
    r = client.get("/cases", headers=auth("auditor-1", "auditor"))
    assert r.status_code == 200
    assert {c["case_id"] for c in r.json()} == {case_ids["a1"], case_ids["both"]}


@pytest.mark.parametrize("role", ["supervisor", "oversight"])
def test_supervisor_and_oversight_see_all(client, auth, case_ids, role):
    r = client.get("/cases", headers=auth("x", role))
    assert r.status_code == 200
    assert {c["case_id"] for c in r.json()} == set(case_ids.values())


def test_case_json_shape_money_as_string(client, auth, case_ids):
    r = client.get(f"/cases/{case_ids['a1']}", headers=auth("auditor-1", "auditor"))
    assert r.status_code == 200
    body = r.json()
    assert body["case_id"] == case_ids["a1"]
    assert body["amount_at_risk"] == "2600.00"
    assert body["evidence_ids"] == ["pay-1a", "pay-1b"]
    assert body["state"] == "open" and body["history"] == []
    for key in ("rule_id", "rule_version", "entity_key", "score", "reason"):
        assert key in body
    listed = client.get("/cases", headers=auth("auditor-1", "auditor")).json()
    assert all(isinstance(c["amount_at_risk"], str) for c in listed)


def test_unassigned_case_returns_404(client, auth, case_ids):
    hidden = client.get(f"/cases/{case_ids['a2']}", headers=auth("auditor-1", "auditor"))
    missing = client.get("/cases/does-not-exist", headers=auth("auditor-1", "auditor"))
    assert hidden.status_code == missing.status_code == 404
    assert hidden.json() == missing.json()


@pytest.mark.parametrize("role", ["data_steward", "admin"])
def test_steward_forbidden_403(client, auth, case_ids, role):
    h = auth("steward-1", role)
    assert client.get("/cases", headers=h).status_code == 403
    assert client.get(f"/cases/{case_ids['a1']}", headers=h).status_code == 403
    r = client.post(f"/cases/{case_ids['a1']}/disposition", headers=h,
                    json={"state": "confirmed", "reason": "x"})
    assert r.status_code == 403
    assert client.post(f"/cases/{case_ids['a1']}/referral", headers=h, json=REF).status_code == 403


def test_no_roles_forbidden_403(client, auth):
    assert client.get("/cases", headers=auth("nobody")).status_code == 403


# --- API: disposition ---------------------------------------------------------------------


def test_auditor_dispositions_assigned_case(client, auth, case_ids, store):
    r = client.post(f"/cases/{case_ids['a1']}/disposition", headers=auth("auditor-1", "auditor"),
                    json={"state": "confirmed", "reason": "Matched invoices"})
    assert r.status_code == 200
    assert r.json()["state"] == "confirmed"
    assert r.json()["history"][0]["actor"] == "auditor-1"
    assert store.get(case_ids["a1"]).confirmed_by == "auditor-1"


def test_auditor_cannot_disposition_unassigned_404(client, auth, case_ids):
    r = client.post(f"/cases/{case_ids['a2']}/disposition", headers=auth("auditor-1", "auditor"),
                    json={"state": "confirmed", "reason": "x"})
    assert r.status_code == 404


def test_oversight_is_read_only_403(client, auth, case_ids):
    h = auth("ov-1", "oversight")
    assert client.get(f"/cases/{case_ids['a1']}", headers=h).status_code == 200
    r = client.post(f"/cases/{case_ids['a1']}/disposition", headers=h,
                    json={"state": "confirmed", "reason": "x"})
    assert r.status_code == 403
    assert client.post(f"/cases/{case_ids['a1']}/referral", headers=h, json=REF).status_code == 403


def test_auditor_plus_oversight_cannot_disposition_unassigned_403(client, auth, case_ids):
    h = auth("auditor-1", "auditor", "oversight")
    assert client.get(f"/cases/{case_ids['a2']}", headers=h).status_code == 200
    r = client.post(f"/cases/{case_ids['a2']}/disposition", headers=h,
                    json={"state": "confirmed", "reason": "x"})
    assert r.status_code == 403


@pytest.mark.parametrize("reason", ["", "   ", "\n\t"])
def test_dismiss_requires_reason_422(client, auth, case_ids, reason, store):
    r = client.post(f"/cases/{case_ids['a1']}/disposition", headers=auth("auditor-1", "auditor"),
                    json={"state": "not_an_exception", "reason": reason})
    assert r.status_code == 422
    assert store.get(case_ids["a1"]).state is CaseState.open


def test_reason_too_long_422(client, auth, case_ids):
    r = client.post(f"/cases/{case_ids['a1']}/disposition", headers=auth("auditor-1", "auditor"),
                    json={"state": "confirmed", "reason": "x" * 2001})
    assert r.status_code == 422


def test_auditor_reason_not_language_guarded(client, auth, case_ids):
    r = client.post(f"/cases/{case_ids['a1']}/disposition", headers=auth("auditor-1", "auditor"),
                    json={"state": "not_an_exception", "reason": "No fraud indicated; valid."})
    assert r.status_code == 200


def test_invalid_transition_409(client, auth, case_ids):
    h = auth("auditor-1", "auditor")
    url = f"/cases/{case_ids['a1']}/disposition"
    assert client.post(url, headers=h, json={"state": "confirmed", "reason": "ok"}).status_code == 200
    assert client.post(url, headers=h, json={"state": "not_an_exception",
                                             "reason": "changed mind"}).status_code == 409
    r = client.post(url, headers=h, json={"state": "referral_approved", "reason": "x"})
    assert r.status_code == 409


# --- API: referral ------------------------------------------------------------------------


def test_auditor_cannot_refer_403(client, auth, case_ids):
    client.post(f"/cases/{case_ids['a1']}/disposition", headers=auth("auditor-1", "auditor"),
                json={"state": "confirmed", "reason": "ok"})
    r = client.post(f"/cases/{case_ids['a1']}/referral", headers=auth("auditor-1", "auditor"), json=REF)
    assert r.status_code == 403


def test_same_person_cannot_confirm_and_refer(client, auth, case_ids, store):
    h = auth("sup-1", "supervisor")
    r = client.post(f"/cases/{case_ids['a2']}/disposition", headers=h,
                    json={"state": "confirmed", "reason": "verified"})
    assert r.status_code == 200
    assert client.post(f"/cases/{case_ids['a2']}/referral", headers=h, json=REF).status_code == 403
    assert store.get(case_ids["a2"]).state is CaseState.confirmed


def test_two_person_referral_succeeds(client, auth, case_ids):
    client.post(f"/cases/{case_ids['a1']}/disposition", headers=auth("auditor-1", "auditor"),
                json={"state": "confirmed", "reason": "verified"})
    r = client.post(f"/cases/{case_ids['a1']}/referral", headers=auth("sup-1", "supervisor"), json=REF)
    assert r.status_code == 200
    assert r.json()["state"] == "referral_pending_second"
    assert r.json()["history"][-1]["actor"] == "sup-1"
    r = client.post(f"/cases/{case_ids['a1']}/referral", headers=auth("sup-2", "supervisor"), json=REF)
    assert r.status_code == 200
    assert r.json()["state"] == "referral_approved" and r.json()["referred_by"] == "sup-2"


def test_referral_from_open_state_409(client, auth, case_ids):
    r = client.post(f"/cases/{case_ids['a1']}/referral", headers=auth("sup-1", "supervisor"), json=REF)
    assert r.status_code == 409


def test_referral_unknown_case_404(client, auth):
    assert client.post("/cases/nope/referral", headers=auth("sup-1", "supervisor"), json=REF).status_code == 404


# --- API: audit, headers, CORS ------------------------------------------------------------


def _records(audit):
    return list(reversed(audit.read(limit=200)))


def test_every_action_audited_and_chain_valid(client, auth, case_ids, audit):
    a1, sup1, sup2, steward = (auth("auditor-1", "auditor"), auth("sup-1", "supervisor"),
                               auth("sup-2", "supervisor"), auth("st-1", "data_steward"))
    c = case_ids["a1"]
    client.get("/cases", headers=a1)                                         # 200
    client.get("/cases", headers=steward)                                    # 403
    client.get(f"/cases/{c}", headers=a1)                                    # 200
    client.get(f"/cases/{case_ids['a2']}", headers=a1)                       # 404
    client.post(f"/cases/{c}/disposition", headers=a1,
                json={"state": "not_an_exception", "reason": " "})           # 422
    client.post(f"/cases/{c}/disposition", headers=a1,
                json={"state": "confirmed", "reason": "verified"})           # 200
    client.post(f"/cases/{c}/referral", headers=a1, json=REF)                          # 403
    client.post(f"/cases/{case_ids['a2']}/referral", headers=sup1, json=REF)           # 409
    client.post(f"/cases/{c}/referral", headers=sup2, json=REF)                        # 200

    assert audit.verify() == (True, None)
    recs = _records(audit)
    assert Counter(r["action"] for r in recs) == {
        "list_cases": 2, "read_case": 2, "disposition": 2, "referral": 3,
    }
    outcomes = [(r["action"], r["detail"]["outcome"]) for r in recs]
    assert outcomes == [
        ("list_cases", 200), ("list_cases", 403), ("read_case", 200), ("read_case", 404),
        ("disposition", 422), ("disposition", 200), ("referral", 403), ("referral", 409),
        ("referral", 200),
    ]
    assert recs[0]["target"] == "cases" and recs[2]["target"] == c
    assert recs[0]["actor"] == "auditor-1" and recs[-1]["actor"] == "sup-2"
    assert "Bearer" not in json.dumps(audit.read(limit=200))


def test_schema_invalid_body_is_audited(client, auth, case_ids, audit):
    r = client.post(f"/cases/{case_ids['a1']}/disposition", headers=auth("auditor-1", "auditor"),
                    json={"state": "bogus", "reason": "x"})
    assert r.status_code == 422
    rec = _records(audit)[-1]
    assert (rec["actor"], rec["action"], rec["detail"]["outcome"]) == ("auditor-1",
                                                                       "disposition", 422)


def test_security_headers(client, auth):
    for r in (client.get("/cases", headers=auth("sup-1", "supervisor")), client.get("/cases")):
        assert r.headers["cache-control"] == "no-store"
        assert r.headers["x-content-type-options"] == "nosniff"


def test_no_cors_when_web_origin_unset(client):
    r = client.options("/cases", headers={"Origin": "https://evil.example",
                                          "Access-Control-Request-Method": "GET"})
    assert "access-control-allow-origin" not in r.headers


def test_cors_only_for_web_origin(store, audit, verifier, monkeypatch):
    monkeypatch.setenv("WEB_ORIGIN", "https://audit.example.gov")
    c = TestClient(create_app(store, audit, verifier))
    ok = c.options("/cases", headers={"Origin": "https://audit.example.gov",
                                      "Access-Control-Request-Method": "GET"})
    assert ok.headers["access-control-allow-origin"] == "https://audit.example.gov"
    bad = c.options("/cases", headers={"Origin": "https://evil.example",
                                       "Access-Control-Request-Method": "GET"})
    assert "access-control-allow-origin" not in bad.headers


def test_wildcard_web_origin_refused(store, audit, verifier, monkeypatch):
    monkeypatch.setenv("WEB_ORIGIN", "*")
    with pytest.raises(ValueError):
        create_app(store, audit, verifier)


# --- dev_app ------------------------------------------------------------------------------


@pytest.mark.parametrize("env", [None, "prod", "DEV"])
def test_dev_app_refuses_outside_dev(monkeypatch, env):
    if env is None:
        monkeypatch.delenv("APP_ENV", raising=False)
    else:
        monkeypatch.setenv("APP_ENV", env)
    with pytest.raises(RuntimeError):
        dev_app()


@pytest.fixture(scope="module")
def synth_dir(tmp_path_factory):
    from scripts.synth import generate
    from tests.extracts import attested_dataset

    d = tmp_path_factory.mktemp("synth")
    attested_dataset(generate(7), d)
    return d


@pytest.fixture
def dev_env(monkeypatch, tmp_path, synth_dir, clean_db, database_url):
    """cwd = tmp_path with out/synth copied in, a detection run and dev tokens written."""
    import shutil

    from detection.run import load_inputs, run_detection, write_run
    from scripts.dev_tokens import main as dev_tokens

    monkeypatch.chdir(tmp_path)
    shutil.copytree(synth_dir, "out/synth")
    result = run_detection(load_inputs(Path("out/synth")))
    write_run(result, Path("out/runs"))
    dev_tokens(["--out", "out/dev"])
    monkeypatch.setenv("APP_ENV", "dev")
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setenv("DEV_INPUT_DIR", "out/synth")
    monkeypatch.setenv("DEV_JWT_PUBLIC_KEY", Path("out/dev/dev_public.txt").read_text())
    monkeypatch.setenv("DEV_USERS", Path("out/dev/users.json").read_text())
    monkeypatch.delenv("WEB_ORIGIN", raising=False)
    return result


def test_dev_app_loads_newest_run_round_robin(dev_env):
    from api.main import _assign_round_robin
    from detection.run import RunResult, write_run

    # an older run with fewer findings must not be picked
    old = RunResult(findings=dev_env.findings[:1], manifest={
        **dev_env.manifest, "run_id": "old", "started_at": "2020-01-01T00:00:00+00:00"})
    write_run(old, Path("out/runs"))
    c = TestClient(dev_app())
    tok = json.loads(Path("out/dev/tokens.json").read_text())["supervisor-1"]
    r = c.get("/cases", headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 200 and len(r.json()) == len(dev_env.findings)
    assert Decimal(r.json()[0]["amount_at_risk"]) > 0

    assert _assign_round_robin(["x", "y", "z"], ["auditor-1", "auditor-2"]) == {
        "x": {"auditor-1"}, "y": {"auditor-2"}, "z": {"auditor-1"}}


def test_dev_app_stops_periodic_verify_on_shutdown(dev_env, monkeypatch):
    import threading

    monkeypatch.setenv("AUDIT_FULL_VERIFY_SECONDS", "0.05")
    with TestClient(dev_app()):
        assert any(t.name == "audit-full-verify" for t in threading.enumerate())
    assert not any(t.name == "audit-full-verify" for t in threading.enumerate())


def test_dev_app_assigns_cases_to_directory_auditors(dev_env):
    c = TestClient(dev_app())
    tokens = json.loads(Path("out/dev/tokens.json").read_text())
    for user in ("auditor-1", "auditor-2"):
        r = c.get("/cases", headers={"Authorization": f"Bearer {tokens[user]}"})
        assert r.status_code == 200 and r.json()


def test_dev_app_refuses_mismatched_inputs(dev_env):
    path = Path("out/synth/payments.csv")
    lines = path.read_text().splitlines()
    cols = lines[0].split(",")
    row = lines[1].split(",")
    row[cols.index("amount")] = "99999.99"
    lines[1] = ",".join(row)
    path.write_text("\n".join(lines) + "\n")
    with pytest.raises(RuntimeError, match="does not match"):
        dev_app()


def test_dev_app_requires_input_dir(dev_env, monkeypatch):
    monkeypatch.delenv("DEV_INPUT_DIR")
    with pytest.raises(RuntimeError, match="DEV_INPUT_DIR"):
        dev_app()


def test_dev_app_requires_database_url(dev_env, monkeypatch):
    monkeypatch.delenv("DATABASE_URL")
    with pytest.raises(RuntimeError, match="DATABASE_URL must point at the dev Postgres database"):
        dev_app()


def test_seed_is_idempotent_under_concurrent_start(dev_env, clean_db):
    barrier = threading.Barrier(2)
    apps, errors = [], []

    def start():
        try:
            barrier.wait()
            apps.append(dev_app())
        except Exception as exc:  # noqa: BLE001 - surfaced by the assertion below
            errors.append(exc)

    threads = [threading.Thread(target=start) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors and len(apps) == 2

    def count():
        with clean_db.connection() as conn:
            return conn.execute("SELECT count(*) AS n FROM cases").fetchone()["n"]

    assert count() == len(dev_env.findings)
    tokens = json.loads(Path("out/dev/tokens.json").read_text())
    h = {"Authorization": f"Bearer {tokens['supervisor-1']}"}
    with TestClient(apps[0]) as c:
        case_id = c.get("/cases", headers=h).json()[0]["case_id"]
        assert c.post(f"/cases/{case_id}/independence", headers=h,
                      json={"statement": "No conflict.", "parties_checked": ["v"]}
                      ).status_code == 200
        r = c.post(f"/cases/{case_id}/disposition", headers=h,
                   json={"state": "confirmed", "reason": "ok"})
        assert r.status_code == 200
    with TestClient(apps[1]):
        pass
    with TestClient(dev_app()) as c3:
        assert c3.get(f"/cases/{case_id}", headers=h).json()["state"] == "confirmed"
    assert count() == len(dev_env.findings)


def test_dev_app_refuses_stale_source_data(dev_env):
    from detection.run import load_inputs, run_detection, write_run
    from scripts.synth import generate, write_dataset

    with TestClient(dev_app()):
        pass
    other = Path("out/synth2")
    other.mkdir()
    write_dataset(generate(8), other)
    newer = run_detection(load_inputs(other))
    newer.manifest["started_at"] = "2999-01-01T00:00:00+00:00"
    assert newer.manifest["input_sha256"] != dev_env.manifest["input_sha256"]
    write_run(newer, Path("out/runs"))
    with pytest.raises(RuntimeError, match="stored source data does not match"):
        dev_app()


def test_dev_app_serves_evidence(dev_env):
    c = TestClient(dev_app())
    tokens = json.loads(Path("out/dev/tokens.json").read_text())
    h = {"Authorization": f"Bearer {tokens['supervisor-1']}"}
    case_id = c.get("/cases", headers=h).json()[0]["case_id"]
    r = c.get(f"/cases/{case_id}/evidence", headers=h)
    assert r.status_code == 200


def test_auth_checked_before_body_validation(client, case_ids, audit):
    r = client.post(f"/cases/{case_ids['a1']}/disposition", json={"state": "bogus"})
    assert r.status_code == 401
    assert [rec["action"] for rec in _records(audit)] == ["auth_failed"]


# --- fix round 1: audit atomicity and malformed bodies -------------------------------------


class _FailingAudit:
    """Wraps the real AuditLog; raises on append for the given action."""

    def __init__(self, inner, fail_action):
        self.inner, self.fail_action = inner, fail_action

    def append(self, actor, action, target, detail):
        if action == self.fail_action:
            raise OSError("disk full")
        return self.inner.append(actor, action, target, detail)


def test_audit_failure_leaves_state_unchanged(store, audit, verifier, auth, case_ids,
                                              monkeypatch):
    monkeypatch.delenv("WEB_ORIGIN", raising=False)
    c = TestClient(create_app(store, _FailingAudit(audit, "disposition"), verifier),
                   raise_server_exceptions=False)
    r = c.post(f"/cases/{case_ids['a1']}/disposition", headers=auth("auditor-1", "auditor"),
               json={"state": "confirmed", "reason": "ok"})
    assert r.status_code == 500
    assert store.get(case_ids["a1"]).state is CaseState.open
    assert store.get(case_ids["a1"]).confirmed_by is None and store.get(case_ids["a1"]).history == []

    store.disposition(case_ids["a1"], CaseState.confirmed, "auditor-1", "ok")
    c = TestClient(create_app(store, _FailingAudit(audit, "referral"), verifier),
                   raise_server_exceptions=False)
    r = c.post(f"/cases/{case_ids['a1']}/referral", headers=auth("sup-1", "supervisor"), json=REF)
    assert r.status_code == 500
    case = store.get(case_ids["a1"])
    assert case.state is CaseState.confirmed and case.referred_by is None
    assert len(case.history) == 1


def test_store_audit_callback_sees_pre_change_snapshot_and_can_veto(store, case_ids):
    seen = []

    def cb(case):
        seen.append(case.state)
        raise RuntimeError("veto")

    with pytest.raises(RuntimeError):
        store.disposition(case_ids["a1"], CaseState.confirmed, "auditor-1", "ok", audit=cb)
    assert seen == [CaseState.open]
    assert store.get(case_ids["a1"]).state is CaseState.open


def test_successful_changes_audited_in_apply_order(client, auth, case_ids, audit, store):
    a1 = auth("auditor-1", "auditor")
    client.post(f"/cases/{case_ids['both']}/disposition", headers=a1,
                json={"state": "needs_follow_up", "reason": "need docs"})
    client.post(f"/cases/{case_ids['a1']}/disposition", headers=a1,
                json={"state": "confirmed", "reason": "ok"})
    client.post(f"/cases/{case_ids['both']}/disposition", headers=a1,
                json={"state": "confirmed", "reason": "docs ok"})
    client.post(f"/cases/{case_ids['a1']}/referral", headers=auth("sup-1", "supervisor"), json=REF)
    recs = [r for r in _records(audit) if r["detail"]["outcome"] == 200]
    assert [r["seq"] for r in recs] == sorted(r["seq"] for r in recs)
    assert [(r["target"], r["detail"].get("to_state")) for r in recs] == [
        (case_ids["both"], "needs_follow_up"), (case_ids["a1"], "confirmed"),
        (case_ids["both"], "confirmed"), (case_ids["a1"], "referral_pending_second"),
    ]
    assert recs[1]["detail"]["from_state"] == "open"
    assert recs[2]["detail"]["from_state"] == "needs_follow_up"


def test_malformed_json_without_token_is_401_and_audited(client, case_ids, audit):
    r = client.post(f"/cases/{case_ids['a1']}/disposition", content=b"{not json",
                    headers={"Content-Type": "application/json"})
    assert r.status_code == 401
    assert r.headers.get("www-authenticate") == "Bearer"
    recs = _records(audit)
    assert [(x["actor"], x["action"], x["detail"]) for x in recs] == [
        ("anonymous", "auth_failed", {"outcome": 401})]


def test_malformed_json_with_bad_token_is_401(client, case_ids, audit, make_token):
    tok = make_token("auditor-1", "auditor", aud="wrong")
    r = client.post(f"/cases/{case_ids['a1']}/disposition", content=b"{not json",
                    headers={"Content-Type": "application/json",
                             "Authorization": f"Bearer {tok}"})
    assert r.status_code == 401
    assert [x["action"] for x in _records(audit)] == ["auth_failed"]


def test_malformed_json_with_valid_token_is_422_and_audited(client, auth, case_ids, audit):
    r = client.post(f"/cases/{case_ids['a1']}/disposition", content=b"{not json",
                    headers={"Content-Type": "application/json",
                             **auth("auditor-1", "auditor")})
    assert r.status_code == 422
    recs = _records(audit)
    assert [(x["actor"], x["action"], x["target"], x["detail"]["outcome"]) for x in recs] == [
        ("auditor-1", "disposition", case_ids["a1"], 422)]


# --- final review fixes ---------------------------------------------------------------------


def test_disposition_reason_in_audit_detail(client, auth, case_ids, audit):
    reason = "Verified against contract 77; not an exception."
    r = client.post(f"/cases/{case_ids['a1']}/disposition", headers=auth("auditor-1", "auditor"),
                    json={"state": "not_an_exception", "reason": reason})
    assert r.status_code == 200
    rec = _records(audit)[-1]
    assert rec["action"] == "disposition" and rec["detail"]["outcome"] == 200
    assert rec["detail"]["reason"] == reason
    assert rec["detail"]["reason_sha256"] == hashlib.sha256(reason.encode("utf-8")).hexdigest()


def test_disposition_reason_in_audit_on_409_and_422(client, auth, case_ids, audit):
    h = auth("auditor-1", "auditor")
    url = f"/cases/{case_ids['a1']}/disposition"
    client.post(url, headers=h, json={"state": "not_an_exception", "reason": "  "})
    assert _records(audit)[-1]["detail"]["outcome"] == 422
    client.post(url, headers=h, json={"state": "confirmed", "reason": "ok"})
    client.post(url, headers=h, json={"state": "not_an_exception", "reason": "changed mind"})
    rec = _records(audit)[-1]
    assert rec["detail"]["outcome"] == 409 and rec["detail"]["reason"] == "changed mind"


def test_unauthenticated_junk_id_target_is_hashed_and_bounded(client, audit):
    junk = "A" * 5000
    assert client.get(f"/cases/{junk}").status_code == 401
    rec = _records(audit)[-1]
    assert rec["action"] == "auth_failed"
    assert rec["target"].startswith("invalid-id:") and len(rec["target"]) == len("invalid-id:") + 16
    assert junk not in json.dumps(audit.read(limit=200))


def test_authenticated_invalid_id_same_404_hashed_target(client, auth, audit):
    r = client.get("/cases/not-a-case-id", headers=auth("sup-1", "supervisor"))
    assert r.status_code == 404 and r.json() == {"detail": "Case not found"}
    assert _records(audit)[-1]["target"].startswith("invalid-id:")


def test_valid_format_id_target_is_raw(client, auth, audit):
    cid = "ab" * 32
    assert client.get(f"/cases/{cid}", headers=auth("sup-1", "supervisor")).status_code == 404
    assert _records(audit)[-1]["target"] == cid


def test_create_app_runs_periodic_verify_and_closes_pool(store, audit, verifier, monkeypatch):
    import threading

    monkeypatch.delenv("WEB_ORIGIN", raising=False)

    class Pool:
        closed = 0

        def close(self):
            Pool.closed += 1

    def running():
        return [t for t in threading.enumerate() if t.name == "audit-full-verify"]

    before = len(running())
    app = create_app(store, audit, verifier, pool=Pool(), full_verify_seconds=60)
    assert len(running()) == before  # nothing starts until the app starts
    with TestClient(app):
        assert len(running()) == before + 1
    assert len(running()) == before
    assert Pool.closed == 1


def test_create_app_starts_no_scan_by_default(store, audit, verifier, monkeypatch):
    import threading

    monkeypatch.delenv("WEB_ORIGIN", raising=False)
    monkeypatch.delenv("AUDIT_FULL_VERIFY_SECONDS", raising=False)

    def running():
        return [t for t in threading.enumerate() if t.name == "audit-full-verify"]

    class Pool:
        closed = 0

        def close(self):
            Pool.closed += 1

    before = len(running())
    with TestClient(create_app(store, audit, verifier, pool=Pool())):
        assert len(running()) == before
    assert Pool.closed == 1


def test_dev_app_loads_documents_when_present(dev_env, clean_db, monkeypatch):
    from scripts.synth import generate
    from scripts.synth_docs import generate_documents

    docs_dir = Path("custom_docs")
    generate_documents(generate(7), seed=7, out_dir=docs_dir)
    from scripts.synth import attest_outputs

    attest_outputs(Path("out/synth"), docs_dir)
    monkeypatch.setenv("DEV_DOCS_DIR", str(docs_dir))
    dev_app()
    with clean_db.connection() as conn:
        n = conn.execute("SELECT count(*) AS n FROM documents").fetchone()["n"]
        pages = conn.execute("SELECT count(*) AS n FROM document_pages").fetchone()["n"]
    assert n > 0 and pages >= n


def test_dev_app_without_documents_continues(dev_env, clean_db, monkeypatch, caplog):
    monkeypatch.delenv("DEV_DOCS_DIR", raising=False)
    with caplog.at_level("INFO"):
        dev_app()
    assert "no invoice documents loaded" in caplog.text
    with clean_db.connection() as conn:
        assert conn.execute("SELECT count(*) AS n FROM documents").fetchone()["n"] == 0


def test_list_and_stats_ignore_notes_and_history(client, store, case_ids, auth, monkeypatch):
    """store.list() skips case_notes and case_history; /cases and /stats bodies are unchanged
    by notes and history, and the detail view still returns them."""
    sup = auth("supervisor-1", "supervisor")
    before = (client.get("/cases", headers=sup).json(), client.get("/stats", headers=sup).json())
    cid = case_ids["a1"]
    note = client.post(f"/cases/{cid}/notes", json={"text": "hello"}, headers=auth("auditor-1", "auditor"))
    assert note.status_code == 200
    store.reassign(cid, "auditor-1", "supervisor-1")  # writes a history entry; assignees unchanged
    assert store.get(cid).history and store.get(cid).notes
    assert client.get("/cases", headers=sup).json() == before[0]
    assert client.get("/stats", headers=sup).json() == before[1]
    detail = client.get(f"/cases/{cid}", headers=sup).json()
    assert detail["notes"] and detail["history"]

    seen: list[str] = []
    real = store._pool.connection

    class _Spy:
        def __init__(self, conn):
            self._c = conn

        def execute(self, query, *a, **k):
            seen.append(str(query))
            return self._c.execute(query, *a, **k)

        def __getattr__(self, name):
            return getattr(self._c, name)

    @contextlib.contextmanager
    def spied():
        with real() as conn:
            yield _Spy(conn)

    monkeypatch.setattr(store._pool, "connection", spied, raising=False)
    store.list()
    assert seen and not any("case_notes" in q or "case_history" in q for q in seen)


def test_disposition_audit_detail_unchanged_by_hook_order(client, auth, audit, case_ids):
    r = client.post(f"/cases/{case_ids['a1']}/disposition", headers=auth("auditor-1", "auditor"),
                    json={"state": "confirmed", "reason": "checked"})
    assert r.status_code == 200
    rec = next(x for x in audit.read(kind="changes") if x["action"] == "disposition")
    assert rec["detail"] == {
        "outcome": 200, "from_state": "open", "to_state": "confirmed", "reason": "checked",
        "reason_sha256": hashlib.sha256(b"checked").hexdigest(),
    }



def test_case_detail_returns_extract_and_rule_parameters(dev_env):
    c = TestClient(dev_app())
    tok = json.loads(Path("out/dev/tokens.json").read_text())["supervisor-1"]
    h = {"Authorization": f"Bearer {tok}"}
    case_id = c.get("/cases", headers=h).json()[0]["case_id"]
    body = c.get(f"/cases/{case_id}", headers=h).json()
    assert body["rule_parameters"]["threshold_source"] == "configured default (synthetic)"
    assert body["extract"]["source"] == "synthetic dev"
    assert set(body["extract"]["input_sha256"]) == {"payments", "vendors", "employees",
                                                    "exclusions"}
    assert body["extract"]["input_sha256"] == dev_env.manifest["input_sha256"]
    assert body["extract"]["control_totals"]
    assert body["extract"]["tie_out"]
    assert len(body["extract"]["attestation_sha256"]) == 64


def test_seed_requires_an_extract(clean_db, findings):
    with pytest.raises(ValueError, match="extract_id is required"):
        CaseStore(clean_db).seed(findings, {})
    with clean_db.connection() as conn:
        assert conn.execute("SELECT count(*) AS n FROM cases").fetchone()["n"] == 0


def test_every_seeded_case_has_an_extract(store, clean_db):
    with clean_db.connection() as conn:
        rows = conn.execute("SELECT extract_id FROM cases").fetchall()
    assert rows and all(r["extract_id"] is not None for r in rows)
    assert all(c.extract_id for c in store.list())


def test_dev_app_refuses_when_no_extract_recorded(dev_env, clean_db):
    import json as _json

    manifest = _json.loads(next(Path("out/runs").glob("*/manifest.json")).read_text())
    with clean_db.connection() as conn:
        conn.execute("INSERT INTO src_manifest (id, manifest) VALUES (1, %s::jsonb)",
                     (_json.dumps(manifest),))
    with pytest.raises(RuntimeError, match="no data extract recorded"):
        dev_app()
