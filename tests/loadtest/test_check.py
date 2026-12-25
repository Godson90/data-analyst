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


def test_check_fails_on_count_mismatch_and_tamper(clean_db, pg_pool, database_url, tmp_path):
    audit = AuditLog(pg_pool)
    for i in range(3):
        audit.append("u", "read_stats", "stats", {"outcome": 200, "i": i})
    f = tmp_path / "req.json"
    f.write_text(json.dumps({"audited_requests": 4}))
    ok, msg = check(database_url, f)
    assert not ok and "match=False" in msg
    f.write_text(json.dumps({"audited_requests": 3}))
    with pg_pool.connection() as conn:
        conn.execute("UPDATE audit_log SET actor = 'x' WHERE seq = 2")
    ok, msg = check(database_url, f)
    assert not ok and "bad@" in msg
