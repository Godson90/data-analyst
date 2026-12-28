import threading
import time

import pytest

from api.audit import AuditLog
from db.verify_audit import run_full_verify


@pytest.fixture(autouse=True)
def _interval(monkeypatch):
    monkeypatch.setenv("AUDIT_FULL_VERIFY_SECONDS", "300")


def _seed(log, n=4):
    for i in range(n):
        log.append("auditor@state.gov", "case.view", f"case-{i}", {"i": i})


def _status(pool):
    with pool.connection() as conn:
        return conn.execute("SELECT * FROM audit_verify_status").fetchall()


def _tamper_row(tamper, seq):
    with tamper() as conn:
        conn.execute("UPDATE audit_log SET target = 'edited' WHERE seq = %s", (seq,))


def test_full_verify_writes_ok_status(clean_db):
    log = AuditLog(clean_db)
    _seed(log, 3)
    assert run_full_verify(clean_db) == (True, None)
    (row,) = _status(clean_db)
    assert row["id"] == 1 and row["ok"] is True and row["first_bad_seq"] is None
    assert row["rows_checked"] == 3 and row["head_seq"] == 3
    assert row["checked_at"] is not None
    run_full_verify(clean_db)  # upsert, still one row
    assert len(_status(clean_db)) == 1


def test_missing_status_row_counts_as_ok(clean_db):
    _seed(AuditLog(clean_db), 2)
    assert _status(clean_db) == []
    assert AuditLog(clean_db).verify() == (True, None)


def test_tampered_row_sets_status_bad_and_api_verify_reports_it(clean_db, tamper):
    api = AuditLog(clean_db)  # a long-lived API worker with a warm cache
    _seed(api, 3)
    assert api.verify() == (True, None)
    _tamper_row(tamper, 2)
    api.append("a", "x", "t", {})
    assert api.verify() == (True, None)  # incremental path misses it
    assert run_full_verify(clean_db) == (False, 2)
    (row,) = _status(clean_db)
    assert row["ok"] is False and row["first_bad_seq"] == 2
    assert api.verify() == (False, 2)
    assert AuditLog(clean_db).verify() == (False, 2)


def test_bad_status_is_sticky(clean_db, tamper):
    log = AuditLog(clean_db)
    _seed(log, 3)
    _tamper_row(tamper, 2)
    assert run_full_verify(clean_db) == (False, 2)
    # Even if the tamper were reverted, a later good scan must not overwrite ok = false.
    with tamper() as conn:
        conn.execute("UPDATE audit_log SET target = 'case-1' WHERE seq = 2")
    log2 = AuditLog(clean_db)
    assert log2._scan(upto=3)[0] is True
    run_full_verify(clean_db)
    (row,) = _status(clean_db)
    assert row["ok"] is False and row["first_bad_seq"] == 2
    assert AuditLog(clean_db).verify() == (False, 2)


def test_periodic_scan_loop_writes_status(clean_db, tamper):
    log = AuditLog(clean_db)
    _seed(log, 3)
    _tamper_row(tamper, 2)
    stop = log.start_periodic_verify(0.05, scan=lambda: run_full_verify(clean_db))
    try:
        deadline = time.monotonic() + 3
        while AuditLog(clean_db).verify() != (False, 2) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert AuditLog(clean_db).verify() == (False, 2)
    finally:
        stop()


def test_periodic_verify_thread_stops_and_survives_errors(clean_db):
    log = AuditLog(clean_db)

    def boom(*a, **k):
        raise RuntimeError("db down")

    stop = log.start_periodic_verify(0.01, scan=boom)
    assert any(t.name == "audit-full-verify" for t in threading.enumerate())
    stop()
    assert not any(t.name == "audit-full-verify" for t in threading.enumerate())
