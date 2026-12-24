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
    assert notes[0]["text"] == "Called vendor"
    assert "created_at" in notes[0]
    records = [json.loads(line) for line in audit.path.read_text().splitlines()]
    add = [r for r in records if r["action"] == "add_note"][-1]
    assert add["detail"]["note"] == "Called vendor"


def test_supervisor_can_add_note(client_ev, auth, case_ids):
    r = client_ev.post(f"/cases/{case_ids['a1']}/notes", json={"text": "ok"},
                       headers=auth("sup-1", "supervisor"))
    assert r.status_code == 200


def test_note_blank_after_strip_is_422(client_ev, auth, case_ids):
    r = client_ev.post(f"/cases/{case_ids['a1']}/notes", json={"text": "   "},
                       headers=auth("auditor-1", "auditor"))
    assert r.status_code == 422
    assert r.json() == {"detail": "Note text is required"}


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
