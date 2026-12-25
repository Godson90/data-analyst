from __future__ import annotations

import threading

import pytest

from agents.queue import ActiveJobExists, claim, complete, enqueue, fail, heartbeat
from db.pool import make_pool


def _row(pool, job_id):
    with pool.connection() as conn:
        return conn.execute("SELECT * FROM jobs WHERE id = %s", (job_id,)).fetchone()


def _sql(pool, query, params=()):
    with pool.connection() as conn:
        conn.execute(query, params)


def test_enqueue_and_claim_fifo(clean_db):
    a = enqueue(clean_db, "noop", {"n": 1})
    b = enqueue(clean_db, "noop", {"n": 2})
    j1 = claim(clean_db)
    j2 = claim(clean_db)
    assert (j1.id, j2.id) == (a, b)
    assert j1.payload == {"n": 1} and j1.attempts == 1 and j1.kind == "noop"
    assert claim(clean_db) is None


def test_one_active_job_per_case(clean_db):
    enqueue(clean_db, "analyze", {}, case_id="C1")
    with pytest.raises(ActiveJobExists):
        enqueue(clean_db, "analyze", {}, case_id="C1")
    enqueue(clean_db, "other", {}, case_id="C1")
    job = claim(clean_db)
    complete(clean_db, job.id)
    enqueue(clean_db, "analyze", {}, case_id="C1")


def test_claim_is_exclusive_under_concurrency(clean_db, database_url):
    ids = {enqueue(clean_db, "noop", {}) for _ in range(20)}
    got: list[int] = []
    lock = threading.Lock()

    def work():
        pool = make_pool(database_url, min_size=1, max_size=1)
        try:
            while (job := claim(pool)) is not None:
                with lock:
                    got.append(job.id)
        finally:
            pool.close()

    threads = [threading.Thread(target=work) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert len(got) == 20
    assert set(got) == ids


def test_expired_lease_is_reclaimed(clean_db):
    jid = enqueue(clean_db, "noop", {})
    assert claim(clean_db).id == jid
    assert claim(clean_db) is None
    _sql(clean_db, "UPDATE jobs SET lease_until = now() - interval '1 second'")
    job = claim(clean_db)
    assert job.id == jid and job.attempts == 2


def test_expired_final_attempt_is_failed_not_reclaimed(clean_db):
    jid = enqueue(clean_db, "noop", {})
    _sql(clean_db, "UPDATE jobs SET max_attempts = 1")
    claim(clean_db)
    _sql(clean_db, "UPDATE jobs SET lease_until = now() - interval '1 second'")
    assert claim(clean_db) is None
    row = _row(clean_db, jid)
    assert row["status"] == "failed"
    assert row["last_error"] == "lease expired after final attempt"
    assert row["attempts"] == 1


def test_stale_worker_cannot_complete_reclaimed_job(clean_db):
    jid = enqueue(clean_db, "noop", {})
    old = claim(clean_db)
    _sql(clean_db, "UPDATE jobs SET lease_until = now() - interval '1 second'")
    new = claim(clean_db)
    assert new.id == old.id and new.attempts == 2
    complete(clean_db, old.id, attempt=old.attempts)
    fail(clean_db, old.id, "boom", attempt=old.attempts)
    heartbeat(clean_db, old.id, lease_seconds=3600, attempt=old.attempts)
    row = _row(clean_db, jid)
    assert row["status"] == "running" and row["last_error"] is None
    with clean_db.connection() as conn:
        secs = conn.execute(
            "SELECT extract(epoch FROM lease_until - now()) AS s FROM jobs WHERE id = %s", (jid,)
        ).fetchone()["s"]
    assert secs < 120  # the stale heartbeat (3600 s) did not extend the new lease
    complete(clean_db, new.id, attempt=new.attempts)
    assert _row(clean_db, jid)["status"] == "succeeded"


def test_heartbeat_extends_lease(clean_db):
    jid = enqueue(clean_db, "noop", {})
    job = claim(clean_db, lease_seconds=1)
    heartbeat(clean_db, job.id, lease_seconds=600, attempt=job.attempts)
    with clean_db.connection() as conn:
        secs = conn.execute(
            "SELECT extract(epoch FROM lease_until - now()) AS s FROM jobs WHERE id = %s", (jid,)
        ).fetchone()["s"]
    assert secs > 300


def _delta(pool, jid):
    with pool.connection() as conn:
        return float(
            conn.execute(
                "SELECT extract(epoch FROM run_after - now()) AS s FROM jobs WHERE id = %s", (jid,)
            ).fetchone()["s"]
        )


def test_backoff_schedule(clean_db):
    jid = enqueue(clean_db, "noop", {})
    job = claim(clean_db)
    fail(clean_db, job.id, "e1")
    row = _row(clean_db, jid)
    assert row["status"] == "queued" and row["last_error"] == "e1"
    assert abs(_delta(clean_db, jid) - 30) <= 5
    _sql(clean_db, "UPDATE jobs SET run_after = now()")
    job = claim(clean_db)
    assert job.attempts == 2
    fail(clean_db, job.id, "e2")
    assert abs(_delta(clean_db, jid) - 60) <= 5


def test_third_failure_is_final(clean_db):
    jid = enqueue(clean_db, "noop", {})
    for n in range(1, 4):
        _sql(clean_db, "UPDATE jobs SET run_after = now()")
        job = claim(clean_db)
        assert job.attempts == n
        fail(clean_db, job.id, f"err{n}")
    row = _row(clean_db, jid)
    assert row["status"] == "failed" and row["last_error"] == "err3"
    assert claim(clean_db) is None
