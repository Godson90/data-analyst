from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from agents.kill_switch import model_calls_enabled
from api.main import create_app


@pytest.fixture
def sclient(store, audit, verifier, clean_db, monkeypatch) -> TestClient:
    monkeypatch.delenv("WEB_ORIGIN", raising=False)
    return TestClient(create_app(store, audit, verifier, pool=clean_db))


BODY = {"enabled": False, "reason": "spend review"}


def test_admin_can_set_and_read(sclient, auth, audit, clean_db):
    r = sclient.post("/admin/model-calls", json=BODY, headers=auth("adm", "admin"))
    assert r.status_code == 200 and r.json() == BODY
    assert model_calls_enabled(clean_db) == (False, "spend review")
    g = sclient.get("/admin/model-calls", headers=auth("adm", "admin"))
    assert g.status_code == 200 and g.json() == {"enabled": False, "reason": "spend review"}
    changes = audit.read(kind="changes")
    assert [c["action"] for c in changes] == ["model_kill_switch"]
    assert changes[0]["actor"] == "adm" and changes[0]["detail"]["enabled"] is False
    assert any(r["action"] == "set_model_calls" and r["detail"]["outcome"] == 200
               for r in audit.read(kind="all"))
    assert audit.verify()[0]


@pytest.mark.parametrize("role", ["supervisor", "auditor", "oversight", "data_steward"])
def test_others_cannot_post(sclient, auth, audit, clean_db, role):
    r = sclient.post("/admin/model-calls", json=BODY, headers=auth("u", role))
    assert r.status_code == 403
    assert model_calls_enabled(clean_db) == (True, None)
    assert audit.read(kind="denied")[0]["action"] == "set_model_calls"


def test_get_roles(sclient, auth):
    assert sclient.get("/admin/model-calls", headers=auth("s", "supervisor")).status_code == 200
    assert sclient.get("/admin/model-calls", headers=auth("a", "auditor")).status_code == 403
    assert sclient.get("/admin/model-calls").status_code == 401


def test_blank_reason_is_422(sclient, auth, clean_db):
    r = sclient.post("/admin/model-calls", json={"enabled": False, "reason": " "},
                     headers=auth("adm", "admin"))
    assert r.status_code == 422
    assert model_calls_enabled(clean_db) == (True, None)


def test_admin_still_has_no_case_access(sclient, auth, case_ids):
    assert sclient.get(f"/cases/{case_ids['a1']}", headers=auth("adm", "admin")).status_code == 403
