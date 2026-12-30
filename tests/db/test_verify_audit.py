import json
import logging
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


def test_scan_emits_one_json_event(clean_db, caplog):
    _seed(AuditLog(clean_db), 3)
    with caplog.at_level(logging.INFO, logger="audit.verify"):
        run_full_verify(clean_db, None, 300)
    recs = [r for r in caplog.records if r.name == "audit.verify"]
    assert len(recs) == 1
    assert json.loads(recs[0].getMessage()) == {
        "event": "audit_verify", "ok": True, "bad_seq": None, "head_seq": 3,
        "interval_seconds": 300}


def test_failed_scan_event_names_bad_seq(clean_db, tamper, caplog):
    _seed(AuditLog(clean_db), 3)
    _tamper_row(tamper, 2)
    with caplog.at_level(logging.INFO, logger="audit.verify"):
        run_full_verify(clean_db, None, 300)
    (rec,) = [r for r in caplog.records if r.name == "audit.verify"]
    ev = json.loads(rec.getMessage())
    assert ev["ok"] is False and ev["bad_seq"] == 2 and ev["head_seq"] == 3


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


def test_cli_one_shot_without_setting_fails_fast(database_url, clean_db, monkeypatch, capsys):
    from db import verify_audit

    monkeypatch.delenv("AUDIT_FULL_VERIFY_SECONDS", raising=False)
    monkeypatch.setattr("sys.argv", ["verify_audit", "--url", database_url])
    with pytest.raises(SystemExit) as exc:
        verify_audit.main()
    assert "AUDIT_FULL_VERIFY_SECONDS is not set" in str(exc.value)
    assert _status(clean_db) == []


def test_cli_one_shot_reports_and_records_shared_setting(database_url, clean_db, monkeypatch, capsys):
    from db import verify_audit

    _seed(AuditLog(clean_db))
    monkeypatch.setattr("sys.argv", ["verify_audit", "--url", database_url])
    with pytest.raises(SystemExit) as exc:
        verify_audit.main()
    assert exc.value.code == 0
    assert "audit chain ok" in capsys.readouterr().out
    assert _status(clean_db)[0]["interval_seconds"] == 300.0


def test_cli_every_records_its_own_interval(database_url, clean_db, monkeypatch):
    from db import verify_audit

    monkeypatch.delenv("AUDIT_FULL_VERIFY_SECONDS", raising=False)
    monkeypatch.setattr("sys.argv", ["verify_audit", "--url", database_url, "--every", "0.05"])

    class _Stop:  # main() waits on this; let the loop run briefly, then return
        def set(self):
            pass

        def wait(self):
            time.sleep(0.4)

    monkeypatch.setattr(verify_audit, "threading", type("T", (), {"Event": _Stop}))
    verify_audit.main()
    rows = _status(clean_db)
    assert rows and rows[0]["interval_seconds"] == 0.05
