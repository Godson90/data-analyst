"""QA role, review notes, independence statements and the two-supervisor referral (T6, T7)."""

from __future__ import annotations

import hashlib
import threading
import uuid
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from api.cases import CaseState, NotPermitted
from api.main import create_app
from detection.models import Finding
from tests.api.conftest import record_independence

REF = {"reason": "Approved for referral"}
STMT = {"statement": "I have no relationship with the parties.", "parties_checked": ["vendor-1"]}
NEED = {"detail": "Independence statement required"}


@pytest.fixture
def rclient(store, audit, verifier, clean_db, monkeypatch) -> TestClient:
    monkeypatch.delenv("WEB_ORIGIN", raising=False)
    return TestClient(create_app(store, audit, verifier, pool=clean_db))


@pytest.fixture
def run_id(clean_db, case_ids):
    rid = str(uuid.uuid4())
    body = {"sections": [{"name": "s", "claims": [{"id": "c1"}]}]}
    with clean_db.connection() as conn:
        conn.execute("INSERT INTO agent_runs (run_id, case_id, requested_by)"
                     " VALUES (%s, %s, 'auditor-1')", (rid, case_ids["a1"]))
        conn.execute("INSERT INTO dossiers (run_id, case_id, body, workpaper_md)"
                     " VALUES (%s, %s, %s, '# wp')", (rid, case_ids["a1"], Jsonb(body)))
    return rid


def _disp(c, case, h, state="confirmed"):
    return c.post(f"/cases/{case}/disposition", headers=h, json={"state": state, "reason": "ok"})


def _ref(c, case, h):
    return c.post(f"/cases/{case}/referral", headers=h, json=REF)


def _indep(c, case, h, body=STMT):
    return c.post(f"/cases/{case}/independence", headers=h, json=body)


def _note(c, case, h, body="Please tie the invoice to the PO."):
    return c.post(f"/cases/{case}/review-notes", headers=h, json={"body": body})


def _resolve(c, case, note_id, h, text="Tied out; see workpaper."):
    return c.post(f"/cases/{case}/review-notes/{note_id}/resolution", headers=h,
                  json={"resolution": text})


@pytest.fixture
def confirmed(rclient, auth, case_ids, clean_db):
    """Case a1 confirmed by auditor-1; auditor-1 and supervisors sup-1..3 are independent."""
    record_independence(clean_db, [case_ids["a1"]], ["auditor-1", "sup-1", "sup-2", "sup-3"])
    assert _disp(rclient, case_ids["a1"], auth("auditor-1", "auditor")).status_code == 200
    return case_ids["a1"]


# --- QA role ------------------------------------------------------------------------------


def test_qa_reads_all_but_changes_nothing(rclient, auth, case_ids, clean_db, run_id):
    q = auth("q-1", "qa")
    listed = rclient.get("/cases", headers=q)
    assert listed.status_code == 200 and len(listed.json()) == 3
    for cid in case_ids.values():
        assert rclient.get(f"/cases/{cid}", headers=q).status_code == 200
    assert rclient.get(f"/cases/{case_ids['a1']}/dossier", headers=q).status_code == 200
    assert rclient.get(f"/cases/{case_ids['a1']}/dossier/workpaper", headers=q).status_code == 200
    record_independence(clean_db, case_ids.values(), ["q-1"])
    assert _disp(rclient, case_ids["a1"], q).status_code == 403
    assert _ref(rclient, case_ids["a1"], q).status_code == 403
    assert rclient.post(f"/cases/{case_ids['a1']}/assignment", headers=q,
                        json={"assignee": "auditor-2"}).status_code == 403
    assert rclient.post(f"/cases/{case_ids['a1']}/dossier/workpaper", headers=q,
                        json={"body_md": "x"}).status_code == 403


# --- independence -------------------------------------------------------------------------


def test_independence_gate_on_disposition(rclient, auth, audit, case_ids, clean_db):
    h, cid = auth("auditor-1", "auditor"), case_ids["a1"]
    r = _disp(rclient, cid, h)
    assert r.status_code == 409 and r.json() == NEED
    assert rclient.get(f"/cases/{cid}", headers=h).json()["state"] == "open"
    r = _indep(rclient, cid, h)
    assert r.status_code == 200
    assert _disp(rclient, cid, h).status_code == 200
    rec = next(x for x in audit.read(kind="changes") if x["action"] == "independence_recorded")
    assert rec["actor"] == "auditor-1" and rec["target"] == cid
    assert rec["detail"]["statement_sha256"] == hashlib.sha256(
        STMT["statement"].encode()).hexdigest()
    assert rec["detail"]["parties_count"] == 1
    assert STMT["statement"] not in str(rec["detail"]) and "vendor-1" not in str(rec["detail"])
    with clean_db.connection() as conn:
        row = conn.execute("SELECT * FROM independence_statements").fetchone()
    assert (row["user_id"], row["statement"], row["parties_checked"]) == (
        "auditor-1", STMT["statement"], ["vendor-1"])
    assert audit.verify()[0]


def test_independence_is_per_case_and_per_user(rclient, auth, case_ids):
    a1 = auth("auditor-1", "auditor")
    assert _indep(rclient, case_ids["a1"], a1).status_code == 200
    assert _disp(rclient, case_ids["both"], a1).status_code == 409  # other case
    assert _disp(rclient, case_ids["both"], auth("auditor-2", "auditor")).status_code == 409
    assert _indep(rclient, case_ids["a1"], a1).status_code == 409  # already recorded


def test_independence_gate_on_verification_and_workpaper(rclient, auth, case_ids, run_id):
    cid = case_ids["a1"]
    for h in (auth("auditor-1", "auditor"), auth("q-1", "qa")):
        r = rclient.post(f"/cases/{cid}/dossier/claims/c1/verification", headers=h,
                         json={"verdict": "agree", "note": ""})
        assert r.status_code == 409 and r.json() == NEED
        assert _indep(rclient, cid, h).status_code == 200
        r = rclient.post(f"/cases/{cid}/dossier/claims/c1/verification", headers=h,
                         json={"verdict": "agree", "note": ""})
        assert r.status_code == 200
    h = auth("s-1", "supervisor")
    r = rclient.post(f"/cases/{cid}/dossier/workpaper", headers=h, json={"body_md": "x"})
    assert r.status_code == 409 and r.json() == NEED
    assert _indep(rclient, cid, h).status_code == 200
    assert rclient.post(f"/cases/{cid}/dossier/workpaper", headers=h,
                        json={"body_md": "x"}).status_code == 200


def test_independence_access_and_validation(rclient, auth, case_ids):
    cid = case_ids["a1"]
    assert _indep(rclient, cid, auth("auditor-2", "auditor")).status_code == 404
    assert _indep(rclient, cid, auth("o-1", "oversight")).status_code == 403
    assert _indep(rclient, cid, auth("ad-1", "admin")).status_code == 403
    h = auth("auditor-1", "auditor")
    for bad in ({"statement": " ", "parties_checked": []},
                {"statement": "ok", "parties_checked": ["\u202e"]},
                {"statement": "ok", "parties_checked": ["x"] * 51},
                {"statement": "ok", "parties_checked": "vendor"},
                {"statement": "ok"}):
        assert _indep(rclient, cid, h, bad).status_code == 422
    assert _indep(rclient, cid, h, {"statement": "ok", "parties_checked": []}).status_code == 200


def test_vend_emp_needs_parties_checked(rclient, auth, store, clean_db):
    from tests.extracts import make_extract

    f = Finding(rule_id="VEND_EMP", rule_version="1.0.0", domain="vendor",
                entity_key="vendor-9", evidence_ids=("v-9",), amount_at_risk=Decimal(1),
                reason="A vendor address matches an employee address.", score=0.5)
    store.seed([f], {f.finding_id: {"auditor-1"}}, make_extract(clean_db))
    h = auth("auditor-1", "auditor")
    assert _indep(rclient, f.finding_id, h,
                  {"statement": "ok", "parties_checked": []}).status_code == 422
    assert _indep(rclient, f.finding_id, h, STMT).status_code == 200


# --- review notes -------------------------------------------------------------------------


def test_review_note_roles_and_audit(rclient, auth, audit, case_ids, clean_db, run_id):
    cid = case_ids["a1"]
    assert _note(rclient, cid, auth("auditor-1", "auditor")).status_code == 403
    assert _note(rclient, cid, auth("o-1", "oversight")).status_code == 403
    r = _note(rclient, cid, auth("q-1", "qa"))
    assert r.status_code == 200
    notes = r.json()["review_notes"]
    assert [(n["author"], n["resolution"]) for n in notes] == [("q-1", None)]
    assert notes[0]["run_id"] == run_id
    assert _note(rclient, cid, auth("s-1", "supervisor")).status_code == 200
    assert _note(rclient, cid, auth("q-1", "qa"), " ").status_code == 422
    assert _note(rclient, "nope", auth("q-1", "qa")).status_code == 404
    recs = [x for x in audit.read(kind="changes") if x["action"] == "review_note_added"]
    assert len(recs) == 2 and "tie the invoice" not in str([x["detail"] for x in recs])
    assert recs[0]["detail"]["body_sha256"] == hashlib.sha256(
        b"Please tie the invoice to the PO.").hexdigest()


def test_review_note_resolution_rules(rclient, auth, audit, case_ids, clean_db):
    cid = case_ids["a1"]
    record_independence(clean_db, [cid, case_ids["a2"]], ["s-1", "auditor-1", "sup-2", "q-1"])
    note_id = _note(rclient, cid, auth("s-1", "supervisor")).json()["review_notes"][0]["id"]
    assert _resolve(rclient, cid, note_id, auth("s-1", "supervisor")).status_code == 403  # author
    assert _resolve(rclient, cid, note_id, auth("auditor-2", "auditor")).status_code == 404
    assert _resolve(rclient, cid, note_id, auth("q-1", "qa")).status_code == 403
    assert _resolve(rclient, cid, 999999, auth("auditor-1", "auditor")).status_code == 404
    assert _resolve(rclient, case_ids["a2"], note_id, auth("sup-2", "supervisor")).status_code == 404
    assert _resolve(rclient, cid, note_id, auth("auditor-1", "auditor"), " ").status_code == 422
    r = _resolve(rclient, cid, note_id, auth("auditor-1", "auditor"))
    assert r.status_code == 200
    n = r.json()["review_notes"][0]
    assert (n["resolution"], n["resolved_by"]) == ("Tied out; see workpaper.", "auditor-1")
    assert _resolve(rclient, cid, note_id, auth("sup-2", "supervisor")).status_code == 409
    rec = next(x for x in audit.read(kind="changes") if x["action"] == "review_note_resolved")
    assert rec["detail"]["note_id"] == note_id
    assert rec["detail"]["resolution_sha256"] == hashlib.sha256(
        b"Tied out; see workpaper.").hexdigest()
    assert audit.verify()[0]


def test_resolution_needs_independence(rclient, auth, case_ids):
    cid = case_ids["a1"]
    note_id = _note(rclient, cid, auth("q-1", "qa")).json()["review_notes"][0]["id"]
    h = auth("sup-1", "supervisor")
    r = _resolve(rclient, cid, note_id, h)
    assert r.status_code == 409 and r.json() == NEED
    assert _indep(rclient, cid, h).status_code == 200
    assert _resolve(rclient, cid, note_id, h).status_code == 200


def test_referral_needs_independence(rclient, auth, case_ids, clean_db):
    cid = case_ids["a1"]
    record_independence(clean_db, [cid], ["auditor-1"])
    assert _disp(rclient, cid, auth("auditor-1", "auditor")).status_code == 200
    h = auth("sup-9", "supervisor")
    r = _ref(rclient, cid, h)
    assert r.status_code == 409 and r.json() == NEED
    assert rclient.get(f"/cases/{cid}", headers=h).json()["state"] == "confirmed"
    assert _indep(rclient, cid, h).status_code == 200
    assert _ref(rclient, cid, h).status_code == 200


# --- two-supervisor referral --------------------------------------------------------------


def test_two_distinct_supervisors_reach_referral_approved(rclient, auth, audit, confirmed):
    r = _ref(rclient, confirmed, auth("sup-1", "supervisor"))
    assert r.status_code == 200
    body = r.json()
    assert body["state"] == "referral_pending_second" and body["referred_by"] is None
    assert [a["approver"] for a in body["referral_approvals"]] == ["sup-1"]
    assert _ref(rclient, confirmed, auth("sup-1", "supervisor")).status_code == 403  # twice
    r = _ref(rclient, confirmed, auth("sup-2", "supervisor"))
    assert r.status_code == 200
    body = r.json()
    assert body["state"] == "referral_approved" and body["referred_by"] == "sup-2"
    assert [h["to_state"] for h in body["history"]] == [
        "confirmed", "referral_pending_second", "referral_approved"]
    assert _ref(rclient, confirmed, auth("sup-3", "supervisor")).status_code == 409
    recs = [x for x in audit.read(kind="changes") if x["action"] == "referral"]
    assert sorted((x["actor"], x["detail"]["approval"], x["detail"]["to_state"]) for x in recs) == [
        ("sup-1", 1, "referral_pending_second"), ("sup-2", 2, "referral_approved")]
    assert all(x["detail"]["reason_sha256"] == hashlib.sha256(REF["reason"].encode()).hexdigest()
               for x in recs)
    assert audit.verify()[0]


def test_confirmer_may_not_approve(rclient, auth, case_ids, clean_db):
    cid = case_ids["a2"]
    record_independence(clean_db, [cid], ["sup-1"])
    h = auth("sup-1", "supervisor")
    assert _disp(rclient, cid, h).status_code == 200
    assert _ref(rclient, cid, h).status_code == 403
    assert rclient.get(f"/cases/{cid}", headers=h).json()["state"] == "confirmed"


def test_claim_verifier_may_not_approve(rclient, auth, confirmed, clean_db, run_id):
    record_independence(clean_db, [confirmed], ["sup-1"])
    h = auth("sup-1", "supervisor")
    assert rclient.post(f"/cases/{confirmed}/dossier/claims/c1/verification", headers=h,
                        json={"verdict": "agree", "note": ""}).status_code == 200
    assert _ref(rclient, confirmed, h).status_code == 403
    assert _ref(rclient, confirmed, auth("sup-2", "supervisor")).status_code == 200


def _verify(c, case, h):
    return c.post(f"/cases/{case}/dossier/claims/c1/verification", headers=h,
                  json={"verdict": "agree", "note": ""})


def test_first_approver_may_not_then_verify_a_claim(rclient, auth, audit, confirmed, clean_db,
                                                    run_id):
    sup1 = auth("sup-1", "supervisor")
    assert _ref(rclient, confirmed, sup1).status_code == 200
    r = _verify(rclient, confirmed, sup1)
    assert r.status_code == 403
    with clean_db.connection() as conn:
        assert conn.execute("SELECT count(*) AS n FROM claim_verifications").fetchone()["n"] == 0
    assert not [x for x in audit.read(kind="changes") if x["action"] == "claim_verified"]
    assert _verify(rclient, confirmed, auth("auditor-1", "auditor")).status_code == 200


def test_second_approval_refused_when_a_first_approver_verified(rclient, auth, confirmed,
                                                                clean_db, run_id):
    assert _ref(rclient, confirmed, auth("sup-1", "supervisor")).status_code == 200
    with clean_db.connection() as conn:  # bypass the API, as a pre-fix race could have
        conn.execute("INSERT INTO claim_verifications (run_id, case_id, claim_id, verifier,"
                     " verdict, note) VALUES (%s, %s, 'c1', 'sup-1', 'agree', '')",
                     (run_id, confirmed))
    r = _ref(rclient, confirmed, auth("sup-2", "supervisor"))
    assert r.status_code == 403
    assert rclient.get(f"/cases/{confirmed}", headers=auth("sup-2", "supervisor")).json()[
        "state"] == "referral_pending_second"


def test_store_verification_by_approver_refused(store, case_ids, clean_db, run_id):
    cid = case_ids["a1"]
    store.disposition(cid, CaseState.confirmed, "auditor-1", "ok")
    store.approve_referral(cid, "sup-1", "r")
    with pytest.raises(NotPermitted):
        store.add_verification(cid, run_id=run_id, claim_id="c1", verifier="sup-1",
                               verdict="agree", note="")


def test_unresolved_review_note_blocks_referral(rclient, auth, confirmed):
    note_id = _note(rclient, confirmed, auth("q-1", "qa")).json()["review_notes"][0]["id"]
    r = _ref(rclient, confirmed, auth("sup-1", "supervisor"))
    assert r.status_code == 409 and "review note" in r.json()["detail"]
    assert _resolve(rclient, confirmed, note_id, auth("sup-2", "supervisor")).status_code == 200
    assert _ref(rclient, confirmed, auth("sup-1", "supervisor")).status_code == 200
    _note(rclient, confirmed, auth("q-1", "qa"))  # a new note blocks the second approval too
    assert _ref(rclient, confirmed, auth("sup-2", "supervisor")).status_code == 409


def test_store_two_supervisor_rule(store, case_ids):
    cid = case_ids["a1"]
    store.disposition(cid, CaseState.confirmed, "sup-1", "ok")
    with pytest.raises(NotPermitted) as exc:
        store.approve_referral(cid, "sup-1", "r")
    assert exc.value.status == 403
    assert store.approve_referral(cid, "sup-2", "r").state is CaseState.referral_pending_second
    with pytest.raises(NotPermitted):
        store.approve_referral(cid, "sup-2", "r")
    case = store.approve_referral(cid, "sup-3", "r")
    assert case.state is CaseState.referral_approved and case.referred_by == "sup-3"


@pytest.mark.parametrize("same_user", [False, True])
def test_concurrent_approvals_never_two_first(store, audit, case_ids, same_user):
    cid = case_ids["a1"]
    store.disposition(cid, CaseState.confirmed, "auditor-1", "ok")
    barrier = threading.Barrier(2)
    outcomes: list = []
    approvers = ["sup-1", "sup-1"] if same_user else ["sup-1", "sup-2"]

    def hook(c):
        audit.append("x", "referral", c.case_id, {"outcome": 200, "from_state": c.state.value})

    def run(approver):
        barrier.wait()
        try:
            outcomes.append(store.approve_referral(cid, approver, "r", audit=hook).state)
        except NotPermitted as exc:
            outcomes.append(exc.status)

    threads = [threading.Thread(target=run, args=(a,)) for a in approvers]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    if same_user:
        assert sorted(map(str, outcomes)) == ["403", "referral_pending_second"]
    else:
        assert sorted(outcomes) == [CaseState.referral_approved, CaseState.referral_pending_second]
    froms = sorted(r["detail"]["from_state"] for r in audit.read(kind="all"))
    assert froms == (["confirmed"] if same_user else ["confirmed", "referral_pending_second"])
