import json

from api.audit import AuditLog
from loadtest.check import check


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
    f = tmp_path / "req.json"
    f.write_text(json.dumps({"audited_requests": 3}))
    ok, msg = check(database_url, f)
    assert ok, msg
    assert "agent_rows=2" in msg
    f.write_text(json.dumps({"audited_requests": 2}))
    ok, msg = check(database_url, f)
    assert not ok and "match=False" in msg
