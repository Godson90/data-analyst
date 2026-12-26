from __future__ import annotations

import threading
import time

from agents import worker
from agents.queue import enqueue


def _statuses(pool):
    with pool.connection() as conn:
        return [r["status"] for r in conn.execute("SELECT status FROM jobs ORDER BY id")]


def _run(pool, concurrency=2, poll=0.05):
    stop = threading.Event()
    t = threading.Thread(
        target=worker.run_worker,
        args=(pool,),
        kwargs={"concurrency": concurrency, "stop": stop, "poll_seconds": poll},
    )
    t.start()
    return stop, t


def _wait(pred, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.05)
    return False


def test_worker_runs_noop_jobs(clean_db):
    for _ in range(5):
        enqueue(clean_db, "noop", {})
    stop, t = _run(clean_db)
    try:
        assert _wait(lambda: _statuses(clean_db) == ["succeeded"] * 5)
    finally:
        stop.set()
        t.join(5)
    assert not t.is_alive()


def test_handler_exception_marks_retry(clean_db, monkeypatch):
    def boom(job):
        raise RuntimeError("kaboom")

    monkeypatch.setitem(worker.HANDLERS, "boom", boom)
    jid = enqueue(clean_db, "boom", {})
    stop, t = _run(clean_db, concurrency=1)
    try:

        def retried():
            with clean_db.connection() as conn:
                r = conn.execute(
                    "SELECT status, attempts FROM jobs WHERE id = %s", (jid,)
                ).fetchone()
            return r["status"] == "queued" and r["attempts"] == 1

        assert _wait(retried)
    finally:
        stop.set()
        t.join(5)
    with clean_db.connection() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = %s", (jid,)).fetchone()
    assert "kaboom" in row["last_error"]
    assert row["status"] == "queued" and row["attempts"] == 1


def test_unknown_kind_fails_job(clean_db):
    jid = enqueue(clean_db, "nonesuch", {})
    stop, t = _run(clean_db, concurrency=1)
    try:

        def done():
            with clean_db.connection() as conn:
                r = conn.execute("SELECT last_error FROM jobs WHERE id = %s", (jid,)).fetchone()
            return r["last_error"] == "unknown job kind"

        assert _wait(done)
    finally:
        stop.set()
        t.join(5)


def test_heartbeat_runs_while_handler_works(clean_db, monkeypatch):
    seen = {}

    def slow(job):
        with clean_db.connection() as conn:
            conn.execute("UPDATE jobs SET lease_until = now() + interval '1 second'")
        time.sleep(0.9)
        with clean_db.connection() as conn:
            seen["secs"] = conn.execute(
                "SELECT extract(epoch FROM lease_until - now()) AS s FROM jobs"
            ).fetchone()["s"]

    monkeypatch.setitem(worker.HANDLERS, "slow", slow)
    jid = enqueue(clean_db, "slow", {})
    stop = threading.Event()
    t = threading.Thread(
        target=worker.run_worker,
        args=(clean_db,),
        kwargs={"concurrency": 1, "stop": stop, "poll_seconds": 0.05, "lease_seconds": 1},
    )
    t.start()
    try:
        assert _wait(lambda: _statuses(clean_db) == ["succeeded"])
    finally:
        stop.set()
        t.join(5)
    assert jid
    assert seen["secs"] > 0.5  # extended by heartbeat (lease_seconds=1 -> beat every ~0.33 s)


def test_main_runs_one_audit_scan_thread_and_stops_it(pg_pool, database_url, monkeypatch):
    seen = []

    def fake_run_worker(pool, **kwargs):
        seen.append(
            sum(t.name == "audit-full-verify" for t in threading.enumerate())
        )

    monkeypatch.setattr("sys.argv", ["worker", "--url", database_url])
    monkeypatch.setenv("AUDIT_FULL_VERIFY_SECONDS", "60")
    monkeypatch.setenv("MODEL_PROVIDER", "scripted")  # main() also wires the dossier job
    monkeypatch.setattr(worker, "HANDLERS", dict(worker.HANDLERS))
    monkeypatch.setattr(worker, "EXPIRED_HANDLERS", {})
    monkeypatch.setattr(worker, "run_worker", fake_run_worker)
    worker.main()
    assert seen == [1]
    assert not any(t.name == "audit-full-verify" for t in threading.enumerate())
