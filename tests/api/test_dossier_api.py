import threading
import uuid

import pytest
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from agents.gateway import utc_today
from api.main import create_app

CAP_MSG = "The daily AI usage limit has been reached. Try again after 00:00 UTC."


@pytest.fixture
def dclient(store, audit, verifier, clean_db, monkeypatch) -> TestClient:
    monkeypatch.delenv("WEB_ORIGIN", raising=False)
    monkeypatch.delenv("AGENT_DAILY_TOKEN_CAP", raising=False)
    return TestClient(create_app(store, audit, verifier, pool=clean_db))


def _count(pool, sql, *args):
    with pool.connection() as conn:
        return conn.execute(sql, args).fetchone()["n"]


def _mk_run(pool, case_id, *, error=None, dossier=False, enqueue_job=True, step=None):
    run_id = str(uuid.uuid4())
    with pool.connection() as conn:
        job_id = None
        if enqueue_job:
            job_id = conn.execute(
                "INSERT INTO jobs (kind, case_id, payload, status) VALUES"
                " ('dossier', %s, %s, %s) RETURNING id",
                (case_id, Jsonb({"run_id": run_id}), "succeeded" if dossier else "queued"),
            ).fetchone()["id"]
        conn.execute(
            "INSERT INTO agent_runs (run_id, case_id, job_id, requested_by, error, current_step)"
            " VALUES (%s,%s,%s,'auditor-1',%s,%s)", (run_id, case_id, job_id, error, step))
        if dossier:
            body = {"sections": [{"name": "s", "claims": [{"id": "c1", "removed": True}]}]}
            conn.execute(
                "INSERT INTO dossiers (run_id, case_id, body, workpaper_md) VALUES (%s,%s,%s,'wp')",
                (run_id, case_id, Jsonb(body)))
    return run_id


def test_request_run_202_and_audited_as_change(dclient, auth, audit, case_ids, clean_db):
    r = dclient.post(f"/cases/{case_ids['a1']}/dossier/runs", headers=auth("auditor-1", "auditor"))
    assert r.status_code == 202
    run_id = r.json()["run_id"]
    assert _count(clean_db, "SELECT count(*) AS n FROM agent_runs WHERE run_id = %s", run_id) == 1
    with clean_db.connection() as conn:
        job = conn.execute("SELECT kind, case_id, payload, status FROM jobs").fetchone()
    assert job["kind"] == "dossier" and job["case_id"] == case_ids["a1"]
    assert job["payload"] == {"run_id": run_id} and job["status"] == "queued"
    changes = audit.read(kind="changes")
    assert len(changes) == 1
    rec = changes[0]
    assert rec["action"] == "dossier_run_requested" and rec["actor"] == "auditor-1"
    assert rec["detail"] == {"outcome": 202, "run_id": run_id}
    assert audit.verify()[0]


def test_second_request_while_active_is_409(dclient, auth, case_ids):
    h = auth("auditor-1", "auditor")
    assert dclient.post(f"/cases/{case_ids['a1']}/dossier/runs", headers=h).status_code == 202
    r = dclient.post(f"/cases/{case_ids['a1']}/dossier/runs", headers=h)
    assert r.status_code == 409
    assert r.json() == {"detail": "A dossier run is already in progress for this case"}


def test_concurrent_run_requests_one_wins(dclient, auth, audit, case_ids, clean_db):
    barrier = threading.Barrier(2)
    codes: list[int] = []
    h = auth("auditor-1", "auditor")

    def go():
        barrier.wait()
        codes.append(dclient.post(f"/cases/{case_ids['a1']}/dossier/runs", headers=h).status_code)

    threads = [threading.Thread(target=go) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(codes) == [202, 409]
    assert _count(clean_db, "SELECT count(*) AS n FROM jobs WHERE kind = 'dossier'") == 1
    assert _count(clean_db, "SELECT count(*) AS n FROM agent_runs") == 1
    assert _count(clean_db, "SELECT count(*) AS n FROM audit_log WHERE action = %s",
                  "dossier_run_requested") == 1
    assert audit.verify()[0]


def test_run_request_refused_when_daily_cap_reached(dclient, auth, case_ids, clean_db,
                                                    monkeypatch):
    monkeypatch.setenv("AGENT_DAILY_TOKEN_CAP", "1000")
    with clean_db.connection() as conn:
        conn.execute("INSERT INTO token_usage_daily (day, tokens) VALUES (%s, 1000)",
                     (utc_today(),))
    r = dclient.post(f"/cases/{case_ids['a1']}/dossier/runs", headers=auth("auditor-1", "auditor"))
    assert r.status_code == 429 and r.json() == {"detail": CAP_MSG}
    assert _count(clean_db, "SELECT count(*) AS n FROM agent_runs") == 0
    assert _count(clean_db, "SELECT count(*) AS n FROM jobs") == 0


def test_oversight_cannot_request_run(dclient, auth, case_ids, clean_db):
    r = dclient.post(f"/cases/{case_ids['a1']}/dossier/runs", headers=auth("o-1", "oversight"))
    assert r.status_code == 403
    assert _count(clean_db, "SELECT count(*) AS n FROM agent_runs") == 0


def test_supervisor_can_request_run(dclient, auth, case_ids):
    r = dclient.post(f"/cases/{case_ids['a1']}/dossier/runs", headers=auth("s-1", "supervisor"))
    assert r.status_code == 202


def test_unassigned_auditor_gets_404(dclient, auth, case_ids, clean_db):
    r = dclient.post(f"/cases/{case_ids['a2']}/dossier/runs", headers=auth("auditor-1", "auditor"))
    assert r.status_code == 404 and r.json() == {"detail": "Case not found"}
    assert dclient.get(f"/cases/{case_ids['a2']}/dossier",
                       headers=auth("auditor-1", "auditor")).status_code == 404
    assert _count(clean_db, "SELECT count(*) AS n FROM agent_runs") == 0


def test_dossier_shows_latest_run_status_and_succeeded_body(dclient, auth, case_ids, clean_db):
    h = auth("auditor-1", "auditor")
    cid = case_ids["a1"]
    assert dclient.get(f"/cases/{cid}/dossier", headers=h).json() == {"run": None, "dossier": None,
                                                                  "provenance": None}
    done = _mk_run(clean_db, cid, dossier=True)
    body = dclient.get(f"/cases/{cid}/dossier", headers=h).json()
    assert body["run"]["run_id"] == done and body["run"]["status"] == "succeeded"
    assert body["dossier"]["run_id"] == done and body["dossier"]["workpaper_md"] == "wp"
    assert body["dossier"]["sections"][0]["claims"][0]["removed"] is True  # removed claims kept
    newer = _mk_run(clean_db, cid)
    body = dclient.get(f"/cases/{cid}/dossier", headers=h).json()
    assert body["run"]["run_id"] == newer and body["run"]["status"] == "queued"
    assert body["dossier"]["run_id"] == done
    with clean_db.connection() as conn:
        conn.execute("UPDATE jobs SET status='running' WHERE payload->>'run_id' = %s", (newer,))
    assert dclient.get(f"/cases/{cid}/dossier", headers=h).json()["run"]["status"] == "running"
    with clean_db.connection() as conn:
        conn.execute("UPDATE agent_runs SET error='boom' WHERE run_id = %s", (newer,))
    run = dclient.get(f"/cases/{cid}/dossier", headers=h).json()["run"]
    assert run["status"] == "failed" and run["error"] == "boom"
    assert set(run) == {"run_id", "status", "current_step", "error", "created_at", "updated_at"}


@pytest.fixture
def docs(tmp_path, monkeypatch, clean_db, findings):
    root = tmp_path / "docs"
    root.mkdir()
    (root / "a.pdf").write_bytes(b"%PDF-1.4 a")
    (root / "b.pdf").write_bytes(b"%PDF-1.4 b")
    outside = tmp_path / "evil.pdf"
    outside.write_bytes(b"%PDF-1.4 evil")
    monkeypatch.setenv("DEV_DOCS_DIR", str(root))
    rows = [("D00001", "pay-1a", root / "a.pdf"), ("D00002", "pay-2a", root / "b.pdf"),
            ("D00003", "pay-1b", outside)]
    with clean_db.connection() as conn:
        for doc_id, pay, path in rows:
            conn.execute(
                "INSERT INTO documents (doc_id, payment_id, path, sha256, page_count)"
                " VALUES (%s,%s,%s,'x',1)", (doc_id, pay, str(path)))


def test_document_served_for_case(dclient, auth, audit, case_ids, docs):
    r = dclient.get(f"/cases/{case_ids['a1']}/documents/D00001",
                    headers=auth("auditor-1", "auditor"))
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    assert r.content == b"%PDF-1.4 a"
    rec = audit.read(kind="all")[0]
    assert rec["action"] == "read_document" and rec["detail"]["outcome"] == 200


def test_document_of_other_case_is_404(dclient, auth, case_ids, docs):
    h = auth("auditor-1", "auditor")
    assert dclient.get(f"/cases/{case_ids['a1']}/documents/D00002", headers=h).status_code == 404
    assert dclient.get(f"/cases/{case_ids['a1']}/documents/D99999", headers=h).status_code == 404
    assert dclient.get(f"/cases/{case_ids['a1']}/documents/..%2Fa", headers=h).status_code == 404
    assert dclient.get(f"/cases/{case_ids['a1']}/documents/d00001", headers=h).status_code == 404


def test_document_outside_docs_dir_is_not_served(dclient, auth, case_ids, docs):
    r = dclient.get(f"/cases/{case_ids['a1']}/documents/D00003", headers=auth("s-1", "supervisor"))
    assert r.status_code == 404


def test_steps_forbidden_to_auditor(dclient, auth, case_ids, clean_db):
    run_id = _mk_run(clean_db, case_ids["a1"])
    r = dclient.get(f"/cases/{case_ids['a1']}/dossier/runs/{run_id}/steps",
                    headers=auth("auditor-1", "auditor"))
    assert r.status_code == 403


def test_steps_returned_to_supervisor_and_oversight(dclient, auth, case_ids, clean_db):
    run_id = _mk_run(clean_db, case_ids["a1"])
    with clean_db.connection() as conn:
        conn.execute(
            "INSERT INTO agent_steps (run_id, seq, agent, kind, model, request, response,"
            " input_tokens, output_tokens, tokens, outcome) VALUES"
            " (%s,1,'triage','model','m',%s,%s,5,6,11,'ok')",
            (run_id, Jsonb({"q": 1}), Jsonb({"a": 2})))
    for who in (("s-1", "supervisor"), ("o-1", "oversight")):
        r = dclient.get(f"/cases/{case_ids['a1']}/dossier/runs/{run_id}/steps", headers=auth(*who))
        assert r.status_code == 200
        step = r.json()[0]
        assert step["seq"] == 1 and step["request"] == {"q": 1} and step["response"] == {"a": 2}
        assert step["tokens"] == 11 and step["tool"] is None and "created_at" in step


def test_steps_of_other_case_run_is_404(dclient, auth, case_ids, clean_db):
    run_id = _mk_run(clean_db, case_ids["a2"])
    h = auth("s-1", "supervisor")
    assert dclient.get(f"/cases/{case_ids['a1']}/dossier/runs/{run_id}/steps",
                       headers=h).status_code == 404
    assert dclient.get(f"/cases/{case_ids['a1']}/dossier/runs/not-a-uuid/steps",
                       headers=h).status_code == 404


def test_eval_run_never_shadows_dossier_run(dclient, auth, case_ids, clean_db):
    from api.dossier import EVAL_REQUESTER

    h = auth("auditor-1", "auditor")
    cid = case_ids["a1"]
    done = _mk_run(clean_db, cid, dossier=True)
    with clean_db.connection() as conn:
        conn.execute("INSERT INTO agent_runs (run_id, case_id, requested_by) VALUES (%s,%s,%s)",
                     (str(uuid.uuid4()), cid, EVAL_REQUESTER))
    run = dclient.get(f"/cases/{cid}/dossier", headers=h).json()["run"]
    assert run["run_id"] == done and run["status"] == "succeeded"


def test_request_run_records_provenance_and_dossier_returns_it(dclient, auth, case_ids, clean_db):
    h = auth("auditor-1", "auditor")
    run_id = dclient.post(f"/cases/{case_ids['a1']}/dossier/runs", headers=h).json()["run_id"]
    with clean_db.connection() as conn:
        stored = conn.execute("SELECT provenance FROM agent_runs WHERE run_id = %s",
                              (run_id,)).fetchone()["provenance"]
    assert stored["graph_version"] == "3a.1" and stored["prompts"] and stored["models"]
    body = dclient.get(f"/cases/{case_ids['a1']}/dossier", headers=h).json()
    assert body["provenance"] == stored
