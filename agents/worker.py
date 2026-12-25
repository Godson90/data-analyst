"""Worker pool: N threads each claim -> handler -> complete/fail, heartbeating while running."""

from __future__ import annotations

import argparse
import logging
import os
import threading
from collections.abc import Callable

from psycopg_pool import ConnectionPool

from agents.queue import Job, claim, complete, fail, heartbeat
from db.pool import make_pool
from db.verify_audit import start_scan_loop

log = logging.getLogger(__name__)


def _noop(job: Job) -> None:
    return None


HANDLERS: dict[str, Callable[[Job], None]] = {"noop": _noop}


def _heartbeat_loop(
    pool: ConnectionPool, job: Job, lease_seconds: int, done: threading.Event
) -> None:
    while not done.wait(lease_seconds / 3):
        try:
            heartbeat(pool, job.id, lease_seconds=lease_seconds, attempt=job.attempts)
        except Exception:
            log.exception("heartbeat failed for job %s", job.id)


def _run_one(pool: ConnectionPool, job: Job, lease_seconds: int) -> None:
    handler = HANDLERS.get(job.kind)
    if handler is None:
        fail(pool, job.id, "unknown job kind", attempt=job.attempts)
        return
    done = threading.Event()
    beat = threading.Thread(
        target=_heartbeat_loop, args=(pool, job, lease_seconds, done), daemon=True
    )
    beat.start()
    try:
        handler(job)
    except Exception as exc:  # noqa: BLE001 - any handler error is a job failure
        done.set()
        beat.join()
        fail(pool, job.id, f"{type(exc).__name__}: {exc}", attempt=job.attempts)
        return
    done.set()
    beat.join()
    complete(pool, job.id, attempt=job.attempts)


def _loop(pool: ConnectionPool, stop: threading.Event, poll_seconds: float, lease: int) -> None:
    while not stop.is_set():
        try:
            job = claim(pool, lease_seconds=lease)
            if job is None:
                stop.wait(poll_seconds)
                continue
            _run_one(pool, job, lease)
        except Exception:
            log.exception("worker loop error")
            stop.wait(poll_seconds)


def run_worker(
    pool: ConnectionPool,
    *,
    concurrency: int,
    stop: threading.Event,
    poll_seconds: float = 1.0,
    lease_seconds: int = 60,
) -> None:
    threads = [
        threading.Thread(target=_loop, args=(pool, stop, poll_seconds, lease_seconds))
        for _ in range(concurrency)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the agent job worker pool.")
    parser.add_argument("--url", required=True)
    args = parser.parse_args()
    concurrency = int(os.environ.get("AGENT_WORKERS", "4"))
    pool = make_pool(args.url, min_size=1, max_size=concurrency * 2 + 1)
    stop = threading.Event()
    verify_seconds = float(os.environ.get("AUDIT_FULL_VERIFY_SECONDS") or "300")
    stop_scan = start_scan_loop(pool, verify_seconds) if verify_seconds > 0 else None
    try:
        run_worker(pool, concurrency=concurrency, stop=stop)
    except KeyboardInterrupt:
        stop.set()
    finally:
        if stop_scan is not None:
            stop_scan()
        pool.close()


if __name__ == "__main__":
    main()
