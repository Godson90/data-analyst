import json
import uuid

from agents.queue import enqueue
from api.audit import AuditLog
from loadtest.check import check


def _job_run(pool, case_id="c1"):
    """One agent_runs row with a job_id (a requested dossier run)."""
    with pool.connection() as conn:
        conn.execute("INSERT INTO cases (case_id, finding, state) VALUES (%s, '{}'::jsonb, 'open')"
                     " ON CONFLICT DO NOTHING", (case_id,))
    job_id = enqueue(pool, "dossier", {"run_id": "x"}, case_id=case_id)
    with pool.connection() as conn:
        conn.execute("INSERT INTO agent_runs (run_id, case_id, job_id, requested_by)"
                     " VALUES (%s, %s, %s, 'u')", (str(uuid.uuid4()), case_id, job_id))


def test_check_passes_when_rows_match(clean_db, pg_pool, database_url, tmp_path):
    audit = AuditLog(pg_pool)
    for i in range(5):
        audit.append("u", "read_stats", "stats", {"outcome": 200, "i": i})
    f = tmp_path / "req.json"
    f.write_text(json.dumps({"audited_requests": 5}))
    ok, msg = check(database_url, f)
    assert ok, msg


def test_check_fails_on_count_mismatch_and_tamper(clean_db, pg_pool, tamper, database_url, tmp_path):
    audit = AuditLog(pg_pool)
    for i in range(3):
        audit.append("u", "read_stats", "stats", {"outcome": 200, "i": i})
    f = tmp_path / "req.json"
    f.write_text(json.dumps({"audited_requests": 4}))
    ok, msg = check(database_url, f)
    assert not ok and "match=False" in msg
    f.write_text(json.dumps({"audited_requests": 3}))
    with tamper() as conn:
        conn.execute("UPDATE audit_log SET actor = 'x' WHERE seq = 2")
    ok, msg = check(database_url, f)
    assert not ok and "bad@" in msg


def test_check_counts_dossier_202_and_409_but_not_worker_rows(clean_db, pg_pool, database_url, tmp_path):
    audit = AuditLog(pg_pool)
    audit.append("u", "dossier_run_requested", "c1", {"outcome": 202, "run_id": "r"})  # 202
    audit.append("u", "request_dossier_run", "c1", {"outcome": 409})  # run already active
    audit.append("u", "request_dossier_run", "c2", {"outcome": 429})  # daily cap
    audit.append("agent:ledger", "model_call", "c1", {"outcome": 200})  # worker, not a request
    audit.append("system:dossier-worker", "dossier_run_succeeded", "c1", {"outcome": 200})
    _job_run(pg_pool)
    f = tmp_path / "req.json"
    f.write_text(json.dumps({"audited_requests": 3}))
    ok, msg = check(database_url, f)
    assert ok, msg
    assert "agent_rows=2" in msg
    f.write_text(json.dumps({"audited_requests": 2}))
    ok, msg = check(database_url, f)
    assert not ok and "match=False" in msg


def test_check_fails_when_worker_outcomes_differ_from_runs_with_job(
        clean_db, pg_pool, database_url, tmp_path):
    audit = AuditLog(pg_pool)
    audit.append("u", "dossier_run_requested", "c1", {"outcome": 202})
    _job_run(pg_pool)  # a run was requested but the worker never recorded an outcome
    f = tmp_path / "req.json"
    f.write_text(json.dumps({"audited_requests": 1}))
    ok, msg = check(database_url, f)
    assert not ok and "outcomes_match=False" in msg
    assert "worker_run_outcomes=0 agent_runs_with_job=1" in msg
    audit.append("system:dossier-worker", "dossier_run_failed", "c1", {"outcome": 500})
    ok, msg = check(database_url, f)
    assert ok, msg
