"""Worker pool: N threads each claim -> handler -> complete/fail, heartbeating while running."""

from __future__ import annotations

import argparse
import logging
import os
import threading
from collections.abc import Callable

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from agents.queue import Job, claim, complete, fail, heartbeat
from db.pool import make_pool
from db.verify_audit import start_scan_loop

log = logging.getLogger(__name__)


def _noop(job: Job) -> None:
    return None


HANDLERS: dict[str, Callable[[Job], None]] = {"noop": _noop}
# Called with the job row when a job's lease expired on its final attempt (see queue.claim).
EXPIRED_HANDLERS: dict[str, Callable[[dict], None]] = {}


def _on_expired(row: dict) -> None:
    handler = EXPIRED_HANDLERS.get(row.get("kind"))
    if handler is not None:
        handler(row)


def configure_dossier(pool: ConnectionPool, url: str) -> Callable[[], None]:
    """Register the ``dossier`` job: checkpointer on a dedicated connection (``setup()`` runs
    here), gateway from env, tool client per ``AGENT_TOOLS``. Returns a close function."""
    from agents.dossier_job import record_expired, run_dossier
    from agents.gateway import Gateway
    from agents.pipeline import PipelineDeps, make_checkpointer
    from agents.providers import provider_from_env
    from agents.tools import tool_client_from_env
    from api.audit import AuditLog

    conn = psycopg.connect(url, autocommit=True, prepare_threshold=0, row_factory=dict_row)
    try:
        saver = make_checkpointer(conn)
        audit = AuditLog(pool)
        gateway = Gateway(
            pool, provider_from_env(), audit,
            run_budget=int(os.environ.get("AGENT_RUN_TOKEN_BUDGET") or "150000"),
            daily_cap=int(os.environ.get("AGENT_DAILY_TOKEN_CAP") or "3000000"),
        )
    except Exception:
        conn.close()
        raise
    deps = PipelineDeps(
        pool=pool, gateway=gateway, audit=audit, checkpointer=saver,
        tools_for=lambda case_id, run_id: tool_client_from_env(pool, case_id, run_id),
    )
    HANDLERS["dossier"] = lambda job: run_dossier(job, deps)
    EXPIRED_HANDLERS["dossier"] = lambda row: record_expired(pool, audit, row)
    return conn.close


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
            job = claim(pool, lease_seconds=lease, on_expired_final=_on_expired)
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
    close_dossier = configure_dossier(pool, args.url)
    stop_scan = start_scan_loop(pool, verify_seconds) if verify_seconds > 0 else None
    try:
        run_worker(pool, concurrency=concurrency, stop=stop)
    except KeyboardInterrupt:
        stop.set()
    finally:
        if stop_scan is not None:
            stop_scan()
        close_dossier()
        pool.close()


if __name__ == "__main__":
    main()
