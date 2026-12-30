from __future__ import annotations

import json
from decimal import Decimal

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from api.audit import AuditLog
from api.evidence import EvidenceIndex
from api.main import create_app
from api.users import UserDirectory

pytestmark = pytest.mark.usefixtures("independent")  # see conftest

USERS = json.dumps({
    "auditor-1": {"display_name": "Dana R.", "roles": ["auditor"]},
    "auditor-2": {"display_name": "Eli K.", "roles": ["auditor"]},
    "sup-1": {"display_name": "Sam S.", "roles": ["supervisor"]},
})


def _pay(pid):
    return {"payment_id": pid, "vendor_id": "V1", "invoice_no": "INV-1",
            "invoice_date": pd.Timestamp("2026-02-01"), "pay_date": pd.Timestamp("2026-03-04"),
            "amount": Decimal("1300.00"), "agency": "DOT", "po_id": None, "cardholder_id": None}


@pytest.fixture
def client_ev(store, audit, verifier, monkeypatch) -> TestClient:
    monkeypatch.delenv("WEB_ORIGIN", raising=False)
    payments = [_pay(f"pay-{n}{s}") for n in (1, 2, 3) for s in "ab"]
    inputs = {
        "payments": pd.DataFrame(payments),
        "vendors": pd.DataFrame([{"vendor_id": "V1", "name": "Acme", "tin": "11-1111111",
                                  "address": "1 Main St", "bank_account": "000-123",
                                  "phone": "555 0100"}]),
        "employees": pd.DataFrame([{"employee_id": "E1", "name": "Jane Roe",
                                    "address": "9 Elm Ave", "bank_account": None,
                                    "phone": None}]),
        "exclusions": pd.DataFrame([{"source": "SAM", "name": "Other", "tin": "99-9999999"}]),
    }
    return TestClient(create_app(store, audit, verifier, evidence=EvidenceIndex(inputs),
                                 users=UserDirectory.from_json(USERS)))


def test_me_returns_display_name_and_roles(client_ev, auth):
    r = client_ev.get("/me", headers=auth("auditor-1", "supervisor", "auditor"))
    assert r.status_code == 200
    assert r.json() == {"user_id": "auditor-1", "display_name": "Dana R.",
                        "roles": ["auditor", "supervisor"]}


def test_users_listed_for_readers(client_ev, auth, audit):
    r = client_ev.get("/users", headers=auth("sup-1", "supervisor"))
    assert r.status_code == 200
    assert [u["user_id"] for u in r.json()] == ["auditor-1", "auditor-2", "sup-1"]
    assert r.json()[0]["display_name"] == "Dana R."


def test_users_forbidden_for_data_steward(client_ev, auth):
    assert client_ev.get("/users", headers=auth("ds-1", "data_steward")).status_code == 403


def test_evidence_visible_to_assignee(client_ev, auth, case_ids):
    r = client_ev.get(f"/cases/{case_ids['a1']}/evidence", headers=auth("auditor-1", "auditor"))
    assert r.status_code == 200
    assert len(r.json()["payments"]) == 2


def test_evidence_invisible_case_is_404_for_other_auditor(client_ev, auth, case_ids):
    r = client_ev.get(f"/cases/{case_ids['a1']}/evidence", headers=auth("auditor-2", "auditor"))
    assert r.status_code == 404


def test_evidence_503_when_not_configured(client, auth, case_ids):
    r = client.get(f"/cases/{case_ids['a1']}/evidence", headers=auth("auditor-1", "auditor"))
    assert r.status_code == 503
    assert r.json() == {"detail": "Evidence source not configured"}


def test_add_note_by_assignee_then_listed(client_ev, auth, audit, case_ids):
    h = auth("auditor-1", "auditor")
    cid = case_ids["a1"]
    r = client_ev.post(f"/cases/{cid}/notes", json={"text": "  Called vendor  "}, headers=h)
    assert r.status_code == 200
    assert r.json()["case_id"] == cid
    notes = client_ev.get(f"/cases/{cid}/notes", headers=h).json()
    assert len(notes) == 1
    assert notes[0]["author"] == "auditor-1"
    assert notes[0]["text"] == "  Called vendor  "  # stored exactly as entered
    assert "created_at" in notes[0]
    records = list(reversed(audit.read(limit=200)))
    add = [r for r in records if r["action"] == "add_note"][-1]
    assert add["detail"]["note"] == "  Called vendor  "


def test_supervisor_can_add_note(client_ev, auth, case_ids):
    r = client_ev.post(f"/cases/{case_ids['a1']}/notes", json={"text": "ok"},
                       headers=auth("sup-1", "supervisor"))
    assert r.status_code == 200


def test_note_blank_after_strip_is_422(client_ev, auth, case_ids):
    r = client_ev.post(f"/cases/{case_ids['a1']}/notes", json={"text": "   "},
                       headers=auth("auditor-1", "auditor"))
    assert r.status_code == 422


def test_note_over_2000_chars_is_422(client_ev, auth, case_ids):
    r = client_ev.post(f"/cases/{case_ids['a1']}/notes", json={"text": "x" * 2001},
                       headers=auth("auditor-1", "auditor"))
    assert r.status_code == 422


def test_oversight_cannot_add_note(client_ev, auth, case_ids):
    r = client_ev.post(f"/cases/{case_ids['a1']}/notes", json={"text": "hi"},
                       headers=auth("ov-1", "oversight"))
    assert r.status_code == 403


def test_other_auditor_note_is_404(client_ev, auth, case_ids):
    r = client_ev.post(f"/cases/{case_ids['a1']}/notes", json={"text": "hi"},
                       headers=auth("auditor-2", "auditor"))
    assert r.status_code == 404


def test_note_audit_failure_vetoes_note(client_ev, auth, audit, case_ids, monkeypatch):
    real = AuditLog.append

    def boom(self, actor, action, target, detail):
        if action == "add_note":
            raise OSError("disk full")
        return real(self, actor, action, target, detail)

    monkeypatch.setattr(AuditLog, "append", boom)
    h = auth("auditor-1", "auditor")
    cid = case_ids["a1"]
    r = client_ev.post(f"/cases/{cid}/notes", json={"text": "hello"}, headers=h)
    assert r.status_code == 500
    assert client_ev.get(f"/cases/{cid}/notes", headers=h).json() == []


def test_case_detail_includes_notes(client_ev, auth, case_ids):
    h = auth("auditor-1", "auditor")
    cid = case_ids["a1"]
    client_ev.post(f"/cases/{cid}/notes", json={"text": "n1"}, headers=h)
    assert client_ev.get(f"/cases/{cid}", headers=h).json()["notes"][0]["text"] == "n1"


def _assign(client, headers, case_id, assignee):
    return client.post(f"/cases/{case_id}/assignment", json={"assignee": assignee},
                       headers=headers)


def test_supervisor_reassigns_and_old_assignee_loses_access(client_ev, auth, case_ids):
    r = _assign(client_ev, auth("sup-1", "supervisor"), case_ids["a1"], "auditor-2")
    assert r.status_code == 200
    body = r.json()
    assert body["assignees"] == ["auditor-2"]
    assert body["history"][-1]["event"] == "assignment"
    assert body["history"][-1]["from"] == ["auditor-1"]
    assert body["history"][-1]["to"] == "auditor-2"
    url = f"/cases/{case_ids['a1']}"
    assert client_ev.get(url, headers=auth("auditor-1", "auditor")).status_code == 404
    assert client_ev.get(url, headers=auth("auditor-2", "auditor")).status_code == 200


def test_reassign_audit_records_from_and_to(client_ev, auth, audit, case_ids):
    r = _assign(client_ev, auth("sup-1", "supervisor"), case_ids["a1"], "auditor-2")
    assert r.status_code == 200
    rec = [x for x in audit.read(limit=50) if x["action"] == "assignment"][-1]
    assert rec["detail"]["from"] == ["auditor-1"]
    assert rec["detail"]["to"] == "auditor-2"


def test_reassign_audit_failure_vetoes_change(client_ev, auth, audit, case_ids, store, monkeypatch):
    real = AuditLog.append

    def boom(self, actor, action, target, detail):
        if action == "assignment":
            raise OSError("disk full")
        return real(self, actor, action, target, detail)

    monkeypatch.setattr(AuditLog, "append", boom)
    r = _assign(client_ev, auth("sup-1", "supervisor"), case_ids["a1"], "auditor-2")
    assert r.status_code == 500
    assert store.get(case_ids["a1"]).assignees == {"auditor-1"}


def test_auditor_cannot_reassign(client_ev, auth, case_ids):
    r = _assign(client_ev, auth("auditor-1", "auditor"), case_ids["a1"], "auditor-2")
    assert r.status_code == 403


def test_reassign_unknown_case_is_404(client_ev, auth):
    assert _assign(client_ev, auth("sup-1", "supervisor"), "0" * 64, "auditor-2").status_code == 404


def test_reassign_to_unknown_user_is_422(client_ev, auth, case_ids, store):
    r = _assign(client_ev, auth("sup-1", "supervisor"), case_ids["a1"], "nobody")
    assert r.status_code == 422
    assert r.json() == {"detail": "Unknown auditor"}
    assert store.get(case_ids["a1"]).assignees == {"auditor-1"}


def test_stats_scoped_to_visible_cases(client_ev, auth):
    a = client_ev.get("/stats", headers=auth("auditor-1", "auditor"))
    assert a.status_code == 200
    assert a.json()["totals"]["cases"] == 2
    s = client_ev.get("/stats", headers=auth("sup-1", "supervisor"))
    assert s.json()["totals"]["cases"] == 3
    assert s.json()["totals"]["amount_at_risk"] == "2850.09"
    assert client_ev.get("/stats", headers=auth("ds-1", "data_steward")).status_code == 403


def test_stats_audit_target_is_readable(client_ev, auth, audit):
    client_ev.get("/stats", headers=auth("sup-1", "supervisor"))
    client_ev.get("/cases/users2", headers=auth("sup-1", "supervisor"))
    recs = audit.read()
    assert recs[1]["action"] == "read_stats" and recs[1]["target"] == "stats"
    assert recs[0]["target"].startswith("invalid-id:")


def test_me_audit_target_is_me(client_ev, auth, audit):
    client_ev.get("/me", headers=auth("auditor-1", "auditor"))
    assert audit.read(limit=1)[0]["target"] == "me"


def test_audit_read_supervisor_only(client_ev, auth, monkeypatch):
    monkeypatch.setenv("APP_ENV", "dev")
    assert client_ev.get("/audit", headers=auth("auditor-1", "auditor")).status_code == 403
    r = client_ev.get("/audit", headers=auth("ov-1", "oversight"))
    assert r.status_code == 200
    assert r.json()["verified"] is True
    assert client_ev.get("/audit?limit=0", headers=auth("ov-1", "oversight")).status_code == 422
    assert client_ev.get("/audit?limit=201", headers=auth("ov-1", "oversight")).status_code == 422


def test_audit_read_does_not_include_its_own_record(client_ev, auth, audit):
    client_ev.get("/me", headers=auth("sup-1", "supervisor"))
    r = client_ev.get("/audit", headers=auth("sup-1", "supervisor"))
    actions = [rec["action"] for rec in r.json()["records"]]
    assert actions == ["read_me"]
    assert audit.read(limit=1)[0]["action"] == "read_audit"
    page = client_ev.get("/audit?limit=1&before=2", headers=auth("sup-1", "supervisor"))
    assert [rec["seq"] for rec in page.json()["records"]] == [1]


def test_audit_kind_filter(client_ev, auth, case_ids):
    body = {"state": "confirmed", "reason": "checked"}
    ok = client_ev.post(f"/cases/{case_ids['a1']}/disposition", json=body,
                        headers=auth("auditor-1", "auditor"))
    assert ok.status_code == 200
    denied = client_ev.post(f"/cases/{case_ids['a1']}/disposition", json=body,
                            headers=auth("ov-1", "oversight"))
    assert denied.status_code == 403
    client_ev.get("/me", headers=auth("auditor-1", "auditor"))
    h = auth("sup-1", "supervisor")

    def actions(query):
        r = client_ev.get(f"/audit{query}", headers=h)
        assert r.status_code == 200
        return [(x["action"], x["detail"].get("outcome")) for x in r.json()["records"]]

    assert actions("?kind=changes") == [("disposition", 200)]
    assert actions("?kind=denied") == [("disposition", 403)]
    everything = actions("")
    assert {("disposition", 200), ("disposition", 403), ("read_me", 200)} <= set(everything)
    assert ("read_audit", 200) in everything  # earlier reads of the log are audited too
    assert set(actions("?kind=all")) == set(everything)
    assert client_ev.get("/audit?kind=bogus", headers=h).status_code == 422


def _vendor_case_app(audit, verifier, evidence):
    from detection.models import Finding

    f = Finding(rule_id="duplicate_payment", rule_version="1.0.0", domain="payments",
                entity_key="V1", evidence_ids=("pay-1a", "pay-1b"),
                amount_at_risk=Decimal("10.00"), reason="r", score=0.9)
    from api.cases import CaseStore
    from tests.extracts import make_extract

    store = CaseStore.from_findings(audit._pool, [f], {f.finding_id: {"auditor-1"}},
                                    make_extract(audit._pool))
    return TestClient(create_app(store, audit, verifier, evidence=evidence)), f.finding_id


def _ev_index():
    return EvidenceIndex({
        "payments": pd.DataFrame([_pay("pay-1a"), _pay("pay-1b")]),
        "vendors": pd.DataFrame([{"vendor_id": "V1", "name": "Acme", "tin": "1", "address": "a",
                                  "bank_account": "b", "phone": "p"}]),
        "employees": pd.DataFrame([{"employee_id": "E1", "name": "J", "address": "x",
                                    "bank_account": None, "phone": None}]),
        "exclusions": pd.DataFrame([{"source": "SAM", "name": "O", "tin": "9"}]),
    })


def test_vendor_name_on_summary_and_detail_with_evidence(audit, verifier, auth, monkeypatch):
    monkeypatch.delenv("WEB_ORIGIN", raising=False)
    c, cid = _vendor_case_app(audit, verifier, _ev_index())
    h = auth("auditor-1", "auditor")
    assert c.get("/cases", headers=h).json()[0]["vendor_name"] == "Acme"
    assert c.get(f"/cases/{cid}", headers=h).json()["vendor_name"] == "Acme"


def test_vendor_name_is_none_without_evidence(audit, verifier, auth, monkeypatch):
    monkeypatch.delenv("WEB_ORIGIN", raising=False)
    c, cid = _vendor_case_app(audit, verifier, None)
    h = auth("auditor-1", "auditor")
    assert c.get("/cases", headers=h).json()[0]["vendor_name"] is None
    assert c.get(f"/cases/{cid}", headers=h).json()["vendor_name"] is None
