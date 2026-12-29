import hashlib
import uuid

import pytest
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from api.main import create_app

pytestmark = pytest.mark.usefixtures("independent")  # see conftest

DRAFT = "# Workpaper\nline one\nline two\n"


@pytest.fixture
def rclient(store, audit, verifier, clean_db, monkeypatch) -> TestClient:
    monkeypatch.delenv("WEB_ORIGIN", raising=False)
    return TestClient(create_app(store, audit, verifier, pool=clean_db))


@pytest.fixture
def run_id(clean_db, case_ids):
    rid = str(uuid.uuid4())
    body = {"sections": [{"name": "s", "claims": [{"id": "c1"}, {"id": "c2"}]}]}
    with clean_db.connection() as conn:
        conn.execute("INSERT INTO agent_runs (run_id, case_id, requested_by) VALUES (%s,%s,'auditor-1')",
                     (rid, case_ids["a1"]))
        conn.execute("INSERT INTO dossiers (run_id, case_id, body, workpaper_md) VALUES (%s,%s,%s,%s)",
                     (rid, case_ids["a1"], Jsonb(body), DRAFT))
    return rid


def _v(client, case, claim, headers, verdict="agree", note=""):
    return client.post(f"/cases/{case}/dossier/claims/{claim}/verification", headers=headers,
                       json={"verdict": verdict, "note": note})


def _wp(client, case, headers, body):
    return client.post(f"/cases/{case}/dossier/workpaper", headers=headers, json={"body_md": body})


def test_verification_role_matrix(rclient, auth, case_ids, run_id):
    a1 = case_ids["a1"]
    assert _v(rclient, a1, "c1", auth("auditor-1", "auditor")).status_code == 200
    assert _v(rclient, a1, "c1", auth("s-1", "supervisor")).status_code == 200
    assert _v(rclient, a1, "c1", auth("q-1", "qa")).status_code == 200
    assert _v(rclient, a1, "c1", auth("auditor-2", "auditor")).status_code == 404
    assert _v(rclient, a1, "c1", auth("o-1", "oversight")).status_code == 403
    assert _v(rclient, a1, "c1", auth("ad-1", "admin")).status_code == 403


@pytest.mark.parametrize("verdict", ["agree", "disagree", "could_not_trace"])
def test_each_verdict_stored_and_audited(rclient, auth, audit, case_ids, run_id, clean_db, verdict):
    note = "checked the invoice"
    r = _v(rclient, case_ids["a1"], "c2", auth("auditor-1", "auditor"), verdict, note)
    assert r.status_code == 200
    with clean_db.connection() as conn:
        row = conn.execute("SELECT * FROM claim_verifications").fetchone()
    assert (row["verdict"], row["claim_id"], row["verifier"], row["note"]) == (
        verdict, "c2", "auditor-1", note)
    assert str(row["run_id"]) == run_id
    rec = audit.read(kind="changes")[-1]
    assert rec["action"] == "claim_verified"
    assert rec["detail"]["note_sha256"] == hashlib.sha256(note.encode()).hexdigest()
    assert note not in str(rec["detail"])
    assert audit.verify()[0]


def test_empty_note_only_for_agree(rclient, auth, case_ids, run_id, clean_db):
    h = auth("auditor-1", "auditor")
    assert _v(rclient, case_ids["a1"], "c1", h, "agree", "").status_code == 200
    assert _v(rclient, case_ids["a1"], "c1", h, "disagree", "").status_code == 422
    assert _v(rclient, case_ids["a1"], "c1", h, "could_not_trace", "  ").status_code == 422
    assert _v(rclient, case_ids["a1"], "c1", h, "bogus", "x").status_code == 422
    assert _v(rclient, case_ids["a1"], "c1", h, "agree", "a\x00b").status_code == 422
    with clean_db.connection() as conn:
        assert conn.execute("SELECT count(*) AS n FROM claim_verifications").fetchone()["n"] == 1


def test_unknown_claim_404_and_no_dossier(rclient, auth, case_ids, run_id, clean_db):
    h = auth("auditor-1", "auditor")
    assert _v(rclient, case_ids["a1"], "nope", h).status_code == 404
    assert _v(rclient, case_ids["both"], "c1", h).status_code == 404  # no dossier at all
    with clean_db.connection() as conn:
        assert conn.execute("SELECT count(*) AS n FROM claim_verifications").fetchone()["n"] == 0


def test_dossier_get_lists_latest_per_verifier(rclient, auth, case_ids, run_id):
    a1 = case_ids["a1"]
    _v(rclient, a1, "c1", auth("auditor-1", "auditor"), "disagree", "first")
    _v(rclient, a1, "c1", auth("s-1", "supervisor"), "agree")
    _v(rclient, a1, "c1", auth("auditor-1", "auditor"), "agree", "revised")
    d = rclient.get(f"/cases/{a1}/dossier", headers=auth("auditor-1", "auditor")).json()
    claims = {c["id"]: c for c in d["dossier"]["sections"][0]["claims"]}
    vs = claims["c1"]["verifications"]
    assert [(v["verifier"], v["verdict"], v["note"]) for v in vs] == [
        ("auditor-1", "agree", "revised"), ("s-1", "agree", "")]
    assert claims["c2"]["verifications"] == []


def test_workpaper_versions_diff_and_draft_untouched(rclient, auth, audit, case_ids, run_id, clean_db):
    a1, h = case_ids["a1"], auth("auditor-1", "auditor")
    r = rclient.get(f"/cases/{a1}/dossier/workpaper", headers=h).json()
    assert r["current"] == DRAFT and r["versions"] == [] and r["diff"] == ""
    assert _wp(rclient, a1, h, "# Workpaper\nline ONE\nline two\n").status_code == 200
    r2 = _wp(rclient, a1, auth("s-1", "supervisor"), "# Workpaper\nline ONE\nline 2\n")
    assert r2.status_code == 200
    body = rclient.get(f"/cases/{a1}/dossier/workpaper", headers=h).json()
    assert body["ai_draft"] == DRAFT
    assert body["current"] == "# Workpaper\nline ONE\nline 2\n"
    assert [v["author"] for v in body["versions"]] == ["s-1", "auditor-1"]
    assert "-line one" in body["diff"] and "+line ONE" in body["diff"] and "+line 2" in body["diff"]
    assert "+line two" not in body["diff"]
    with clean_db.connection() as conn:
        assert conn.execute("SELECT workpaper_md FROM dossiers").fetchone()["workpaper_md"] == DRAFT
    recs = [r for r in audit.read(kind="changes") if r["action"] == "workpaper_edited"]
    assert {r["detail"]["body_sha256"] for r in recs} == {
        hashlib.sha256(t.encode()).hexdigest()
        for t in ("# Workpaper\nline ONE\nline two\n", "# Workpaper\nline ONE\nline 2\n")}
    assert "line ONE" not in str([r["detail"] for r in recs])
    assert audit.verify()[0]


def test_workpaper_roles_and_limits(rclient, auth, case_ids, run_id):
    a1 = case_ids["a1"]
    assert _wp(rclient, a1, auth("auditor-2", "auditor"), "x").status_code == 404
    assert _wp(rclient, a1, auth("o-1", "oversight"), "x").status_code == 403
    assert _wp(rclient, a1, auth("ad-1", "admin"), "x").status_code == 403
    assert _wp(rclient, a1, auth("q-1", "qa"), "x").status_code == 403
    h = auth("auditor-1", "auditor")
    assert _wp(rclient, a1, h, "").status_code == 422
    assert _wp(rclient, a1, h, "a\x00").status_code == 422
    assert _wp(rclient, a1, h, "x" * 100_001).status_code == 422
    assert _wp(rclient, a1, h, "x" * 100_000).status_code == 200
    assert rclient.get(f"/cases/{a1}/dossier/workpaper", headers=auth("o-1", "oversight")).status_code == 200
