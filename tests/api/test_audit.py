import hashlib
import json
import threading
from datetime import datetime
from decimal import Decimal

import psycopg
import pytest

from api.audit import GENESIS_HASH, AuditLog, canonical_json
from db.export_audit import export_audit
from db.pool import make_pool
from db.tx import bound


@pytest.fixture
def log(clean_db) -> AuditLog:
    return AuditLog(clean_db)


def _seed(log, n=4):
    for i in range(n):
        log.append("auditor@state.gov", "case.view", f"case-{i}", {"i": i})


def _hash_of(record):
    body = {k: v for k, v in record.items() if k != "hash"}
    return hashlib.sha256(canonical_json(body)).hexdigest()


def test_chain_verifies(log):
    first = log.append("a1", "case.create", "case-1", {"amount": Decimal("12.50")})
    second = log.append("a2", "case.update", "case-1", {"status": "open"})

    assert first["seq"] == 1 and second["seq"] == 2
    assert first["prev_hash"] == GENESIS_HASH == "0" * 64
    assert second["prev_hash"] == first["hash"]
    assert first["detail"] == {"amount": "12.50"}  # non-JSON-native -> str
    assert datetime.fromisoformat(first["ts"]).utcoffset().total_seconds() == 0
    assert set(first) == {"seq", "ts", "actor", "action", "target", "detail", "prev_hash", "hash"}
    assert first["hash"] == _hash_of(first)

    stored = log.read()[-1]
    assert stored == first
    assert _hash_of(stored) == stored["hash"]
    assert log.verify() == (True, None)


def test_empty_log_verifies(log):
    assert log.verify() == (True, None)
    assert log.head() == (0, GENESIS_HASH)


def test_jsonb_roundtrip_rehashes_identically(log):
    detail = {"z": [1, 25, None, True], "a": {"nested": "é\u2028x"}, "m": "t", "outcome": 200}
    rec = log.append("a1", "read_case", "t", detail)
    stored = log.read()[0]
    assert stored == rec
    assert _hash_of(stored) == rec["hash"]
    assert AuditLog(log._pool).verify() == (True, None)


def _edit(conn):
    conn.execute("UPDATE audit_log SET detail = '{\"i\":999}' WHERE seq = 2")


def _delete(conn):
    conn.execute("DELETE FROM audit_log WHERE seq = 2")


def _reorder(conn):
    rows = {r["seq"]: r for r in conn.execute("SELECT * FROM audit_log WHERE seq IN (2, 3)")}
    for seq, other in ((2, 3), (3, 2)):
        conn.execute(
            "UPDATE audit_log SET hash = %s, prev_hash = %s WHERE seq = %s",
            (rows[other]["hash"], rows[other]["prev_hash"], seq),
        )


@pytest.mark.parametrize("edit", [_edit, _delete, _reorder])
def test_edit_delete_reorder_detected(log, clean_db, tamper, edit):
    _seed(log)
    assert AuditLog(clean_db).verify() == (True, None)
    with tamper() as conn:
        edit(conn)
    assert AuditLog(clean_db).verify() == (False, 2)


def test_truncation_detected_only_against_anchor(log, clean_db, tamper):
    _seed(log)
    anchor = log.head()
    assert anchor[0] == 4
    with tamper() as conn:
        conn.execute("DELETE FROM audit_log WHERE seq = 4")
        conn.execute(
            "UPDATE audit_head SET seq = 3, hash = (SELECT hash FROM audit_log WHERE seq = 3)"
        )
    fresh = AuditLog(clean_db)
    assert fresh.verify() == (True, None)
    assert fresh.verify(expected_head=anchor) == (False, 4)


def test_stale_head_detected(log, clean_db, tamper):
    _seed(log, 3)
    with tamper() as conn:
        conn.execute("DELETE FROM audit_log WHERE seq = 3")
    assert AuditLog(clean_db).verify() == (False, 3)


def test_credential_keys_refused(log):
    with pytest.raises(ValueError):
        log.append("a", "x", "t", {"Token": "x"})
    with pytest.raises(ValueError):
        log.append("a", "x", "t", {"a": [{"password": 1}]})
    assert log.read() == []
    assert log.head() == (0, GENESIS_HASH)


def test_read_pagination_and_limits(log):
    _seed(log, 5)
    assert [r["seq"] for r in log.read(limit=2)] == [5, 4]
    assert [r["seq"] for r in log.read(limit=2, before=4)] == [3, 2]
    for bad in (0, 201):
        with pytest.raises(ValueError):
            log.read(limit=bad)
    with pytest.raises(ValueError):
        log.read(kind="bogus")


def test_kind_classification_and_filter(log):
    log.append("auditor-1", "read_case", "t", {"outcome": 200})
    log.append("auditor-1", "disposition", "t", {"outcome": 200})
    log.append("auditor-2", "disposition", "t", {"outcome": 403})
    log.append("anonymous", "auth_failed", "t", {"outcome": 401})
    log.append("agent:triage", "model_call", "t", {"outcome": 200})

    def pick(kind):
        return [(r["actor"], r["action"], r["detail"]["outcome"]) for r in log.read(kind=kind)]

    assert pick("changes") == [("auditor-1", "disposition", 200)]
    assert pick("denied") == [("anonymous", "auth_failed", 401), ("auditor-2", "disposition", 403)]
    assert pick("agent") == [("agent:triage", "model_call", 200)]
    assert len(log.read(kind="all")) == 5
    assert "kind" not in log.read()[0]


def test_verify_is_cached_until_head_moves(log, monkeypatch):
    scans = []
    real = log._scan

    def counting(*args, **kw):
        scans.append(1)
        return real(*args, **kw)

    monkeypatch.setattr(log, "_scan", counting)
    _seed(log, 2)
    assert log.verify() == (True, None)
    assert log.verify() == (True, None)
    assert len(scans) == 1
    log.append("a", "x", "t", {})
    assert log.verify() == (True, None)
    assert len(scans) == 2


def test_verify_after_head_moves_scans_only_new_rows(log, clean_db, tamper, monkeypatch):
    _seed(log, 3)
    assert log.verify() == (True, None)
    starts = []
    real = log._scan

    def spying(start=0, *rest, **kw):
        starts.append(start)
        return real(start, *rest, **kw)

    monkeypatch.setattr(log, "_scan", spying)
    log.append("a", "x", "t", {})
    log.append("a", "x", "t", {})
    assert log.verify() == (True, None)
    assert starts == [3]  # rows 1..3 were already verified
    log.append("a", "x", "t", {})
    with tamper() as conn:  # corrupt a row appended after the cached scan
        conn.execute("UPDATE audit_log SET detail = '{\"i\":9}' WHERE seq = 6")
    log.append("a", "x", "t", {})
    assert log.verify() == (False, 6)
    assert log.verify(force=True) == (False, 6)


def test_force_verify_detects_tamper_after_cached_pass(log, clean_db, tamper):
    _seed(log, 3)
    assert log.verify() == (True, None)
    with tamper() as conn:
        conn.execute("UPDATE audit_log SET detail = '{\"i\":999}' WHERE seq = 2")
    assert log.verify() == (True, None)  # cached: head has not moved
    assert log.verify(force=True) == (False, 2)
    assert log.verify() == (False, 2)  # cache refreshed by the forced scan


def test_concurrent_appends_from_separate_pools_are_gap_free(clean_db, database_url):
    errors = []

    def worker(n):
        pool = make_pool(database_url, max_size=2)
        try:
            mine = AuditLog(pool)
            for i in range(50):
                mine.append(f"w{n}", "read_case", f"t{i}", {"outcome": 200})
        except Exception as exc:  # noqa: BLE001 - surfaced below
            errors.append(exc)
        finally:
            pool.close()

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    with clean_db.connection() as conn:
        seqs = conn.execute("SELECT array_agg(seq ORDER BY seq) AS s FROM audit_log").fetchone()["s"]
    assert seqs == list(range(1, 201))
    assert AuditLog(clean_db).verify() == (True, None)


def test_append_joins_bound_transaction(log, clean_db):
    with clean_db.connection() as conn, bound(conn):
        log.append("a", "x", "t", {})
        assert log.head()[0] == 1  # visible inside the transaction
        conn.rollback()
    assert log.read() == []
    assert log.head() == (0, GENESIS_HASH)


def test_export_writes_canonical_jsonl(log, database_url, tmp_path):
    for i in range(3):
        log.append("a", "x", f"t{i}", {"amount": Decimal("1.5"), "i": i})
    out = tmp_path / "audit.jsonl"
    assert export_audit(database_url, out) == 3
    lines = out.read_text(encoding="utf-8").split("\n")
    assert lines.pop() == ""
    expected = list(reversed(log.read()))
    assert lines == [canonical_json(r).decode() for r in expected]
    prev = GENESIS_HASH
    for line in lines:
        rec = json.loads(line)
        assert rec["prev_hash"] == prev and rec["hash"] == _hash_of(rec)
        prev = rec["hash"]


def test_append_rejects_float_and_nul(log):
    for bad in ({"score": 0.5}, {"a": {"b": [1, 2.0]}}, {"note": "a\x00b"},
                {"a": {"k\x00": "v"}}, {"a": ["ok", {"b": "x\x00"}]}):
        with pytest.raises(ValueError):
            log.append("a", "x", "t", bad)
    assert log.read() == []
    assert log.head() == (0, GENESIS_HASH)


def _tamper(tamper, seq):
    with tamper() as conn:
        conn.execute("UPDATE audit_log SET detail = '{\"i\":999}' WHERE seq = %s", (seq,))


def test_incremental_verify_misses_old_row_edit_until_forced(log, tamper):
    _seed(log, 3)
    assert log.verify() == (True, None)
    _tamper(tamper, 2)
    log.append("a", "x", "t", {})  # head moves: incremental scan covers only seq 4
    assert log.verify() == (True, None)  # documented limitation
    assert log.verify(force=True) == (False, 2)
    log.append("a", "x", "t", {})
    assert log._cache[1][0] is False and log._cache[1][1] == 2  # cached result is bad
    assert log.verify() == (False, 2)


def test_bad_result_is_sticky_without_rescanning(log, tamper):
    _seed(log, 3)
    assert log.verify() == (True, None)
    log.append("a", "x", "t", {})
    _tamper(tamper, 4)
    log.append("a", "x", "t", {})  # head moves; the incremental scan sees the bad row 4
    assert log.verify() == (False, 4)
    scans = []
    real = log._scan

    def counting(*args, **kw):
        scans.append(args)
        return real(*args, **kw)

    log._scan = counting
    for _ in range(3):
        log.append("a", "x", "t", {})
        assert log.verify() == (False, 4)  # a broken chain cannot heal by appending
    assert scans == []  # and the request path never rescans
    assert log.verify(force=True) == (False, 4)
    assert len(scans) == 1  # only a forced scan does


def test_cache_is_bounded_not_per_row(log):
    _seed(log, 5)
    assert log.verify() == (True, None)
    state = log._cache[1]
    assert not any(isinstance(x, (list, tuple, dict, set)) for x in state)
    assert (state[0], state[1]) == (True, None)
    log.append("a", "x", "t", {})
    assert log.verify() == (True, None)
    assert log._cache[1][2:] == (6, log.head()[1])
    # anchors earlier than the cached count are still checked (against the stored row)
    first = log.read(limit=200)[-1]
    assert log.verify(expected_head=(1, first["hash"])) == (True, None)
    assert log.verify(expected_head=(1, "f" * 64)) == (False, 1)
    assert log.verify(expected_head=(99, "f" * 64)) == (False, 99)


def test_stale_good_forced_scan_cannot_erase_bad_result(log, tamper):
    _seed(log, 3)
    assert log.verify() == (True, None)
    started = log._generation
    head = log.head()
    stale_good = log._scan()  # a forced scan read rows 1..3 before the edit
    assert stale_good[0]
    _tamper(tamper, 2)  # inside the stale scan's coverage
    assert log.verify(force=True) == (False, 2)  # a newer scan caches the bad result
    log._swap_forced(head, stale_good, started)
    assert log._cache[1][0] is False and log._cache[1][1] == 2  # not erased by the swap
    assert log.verify() == (False, 2)


def test_relabeled_kind_fails_verify(log, tamper):
    _seed(log, 2)
    log.append("sup", "disposition", "case-x", {"outcome": 200, "to_state": "confirmed"})
    log.append("sup", "read_case", "case-y", {"outcome": 200})
    assert log.verify(force=True) == (True, None)
    with tamper() as conn:  # hide the disposition from the default Changes tab
        conn.execute("UPDATE audit_log SET kind = 'read' WHERE seq = 3")
    assert log.verify(force=True) == (False, 3)
    assert AuditLog(log._pool).verify() == (False, 3)


def test_relabeled_kind_on_new_row_fails_incremental_verify(log, tamper):
    _seed(log, 2)
    assert log.verify() == (True, None)
    log.append("sup", "disposition", "case-x", {"outcome": 200, "to_state": "confirmed"})
    with tamper() as conn:
        conn.execute("UPDATE audit_log SET kind = 'read' WHERE seq = 3")
    assert log.verify() == (False, 3)  # incremental scan of the newly appended row


def test_audit_log_rejects_update_and_delete(log, clean_db):
    _seed(log, 2)
    for statement in ("UPDATE audit_log SET actor = 'x' WHERE seq = 1",
                      "UPDATE audit_log SET kind = 'read' WHERE seq = 1",
                      "DELETE FROM audit_log WHERE seq = 2"):
        with pytest.raises(psycopg.errors.Error, match="append-only"), clean_db.connection() as conn:
            conn.execute(statement)
    assert log.verify(force=True) == (True, None)
    log.append("a", "x", "t", {})  # appends are unaffected
    assert log.head()[0] == 3


def _status_row(pool, *, ok=True, age_seconds=0, bad=None):
    with pool.connection() as conn:
        conn.execute("DELETE FROM audit_verify_status")
        conn.execute(
            "INSERT INTO audit_verify_status (id, ok, first_bad_seq, rows_checked, head_seq,"
            " checked_at) VALUES (1, %s, %s, 0, 0, now() - %s * interval '1 second')",
            (ok, bad, age_seconds))


def test_status_outside_dev_needs_a_fresh_ok_row(log, clean_db, monkeypatch):
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.setenv("AUDIT_FULL_VERIFY_SECONDS", "60")
    _seed(log, 2)
    verified, reason = log.status()
    assert verified is False and "no full verification" in reason
    _status_row(clean_db, age_seconds=179)
    assert log.status() == (True, None)
    _status_row(clean_db, age_seconds=181)
    verified, reason = log.status()
    assert verified is False and "out of date" in reason
    _status_row(clean_db, ok=False, bad=2)
    assert log.status() == (False, "chain broken at seq 2")


def test_status_in_dev_keeps_scanning_without_a_row(log, monkeypatch):
    monkeypatch.setenv("APP_ENV", "dev")
    _seed(log, 2)
    assert log.status() == (True, None)


def test_status_unverified_when_worker_interval_differs(log, clean_db, monkeypatch):
    from db.verify_audit import run_full_verify

    monkeypatch.delenv("APP_ENV", raising=False)
    log.append("u", "read", "cases", {"outcome": 200})
    monkeypatch.setenv("AUDIT_FULL_VERIFY_SECONDS", "300")
    run_full_verify(clean_db, log)  # the worker's scan stores interval 300
    assert log.status() == (True, None)
    monkeypatch.setenv("AUDIT_FULL_VERIFY_SECONDS", "60")
    assert log.status() == (False, "verifier interval differs from this process")


def test_status_unverified_when_setting_missing(log, monkeypatch):
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.delenv("AUDIT_FULL_VERIFY_SECONDS", raising=False)
    assert log.status() == (False, "AUDIT_FULL_VERIFY_SECONDS is not set")
