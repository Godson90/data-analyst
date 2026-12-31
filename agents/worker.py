"""Worker pool: N threads each claim -> handler -> complete/fail, heartbeating while running."""

from __future__ import annotations

import argparse
import logging
import os
import threading
from collections.abc import Callable

from psycopg_pool import ConnectionPool

from agents.queue import Job, claim, complete, fail, heartbeat
from common.settings import audit_verify_seconds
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


def configure_dossier(pool: ConnectionPool, url: str, signer=None) -> Callable[[], None]:
    """Register the ``dossier`` job: checkpointer on its own connection pool (``setup()`` runs
    here), gateway from env, tool client per ``AGENT_TOOLS``. Returns a close function."""
    from agents.dossier_job import record_expired, run_dossier
    from agents.gateway import Gateway
    from agents.pipeline import PipelineDeps, checkpoint_pool, make_checkpointer
    from agents.providers import provider_from_env
    from agents.tools import tool_client_from_env
    from api.audit import AuditLog

    conn = checkpoint_pool(url, max_size=int(os.environ.get("AGENT_WORKERS", "4")) + 1)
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
        tools_for=lambda case_id, run_id: tool_client_from_env(pool, case_id, run_id, signer=signer),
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


def check_worker_env() -> str:
    """Refuse an unsafe environment; return ``APP_ENV``. In pilot/prod any ``DEV_*`` variable
    or a local run-token key is an error: the Key Vault signer is required."""
    from agents.run_token import KEY_VAULT_KEY_ID_ENV, SIGNING_KEY_ENV

    env = os.environ.get("APP_ENV")
    if env not in ("dev", "pilot", "prod"):
        raise RuntimeError(f"APP_ENV must be dev, pilot or prod, got {env!r}")
    if env in ("pilot", "prod"):
        dev_vars = sorted(k for k in os.environ if k.startswith("DEV_"))
        if dev_vars:
            raise RuntimeError(
                f"refusing to start with dev settings present: {', '.join(dev_vars)}")
        if os.environ.get(SIGNING_KEY_ENV):
            raise RuntimeError(f"{SIGNING_KEY_ENV} must not be set in {env}: use Key Vault")
        if os.environ.get("AGENT_TOOLS", "http").strip().lower() == "inprocess":
            raise RuntimeError(f"AGENT_TOOLS=inprocess is not allowed in {env}")
        if not (os.environ.get(KEY_VAULT_KEY_ID_ENV) or "").strip():
            raise RuntimeError(f"{KEY_VAULT_KEY_ID_ENV} is required in {env}")
    return env


def _configure_verify_event_log() -> None:
    """Plain stdout handler so each ``audit.verify`` line is valid JSON."""
    import sys

    event_log = logging.getLogger("audit.verify")
    if any(getattr(h, "_audit_verify", False) for h in event_log.handlers):
        return
    handler = logging.StreamHandler(sys.stdout)
    handler._audit_verify = True  # type: ignore[attr-defined]
    handler.setFormatter(logging.Formatter("%(message)s"))
    event_log.addHandler(handler)
    event_log.setLevel(logging.INFO)
    event_log.propagate = False


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the agent job worker pool.")
    parser.add_argument("--url", default=None, help="database URL (default: $DATABASE_URL)")
    args = parser.parse_args()
    # The image CMD carries no --url; with Entra auth the URL has no password (Task 3).
    args.url = args.url or os.environ.get("DATABASE_URL")
    if not args.url:
        parser.error("--url or the DATABASE_URL environment variable is required")
    env = check_worker_env()
    _configure_verify_event_log()
    from agents.run_token import run_token_ttl, signer_from_env

    run_token_ttl()  # fail fast on a bad MCP_RUN_TOKEN_TTL_SECONDS
    signer = None  # built once here and shared by every tool client
    if os.environ.get("AGENT_TOOLS", "http").strip().lower() != "inprocess":
        try:
            signer = signer_from_env()
        except RuntimeError:
            if env != "dev":  # dev may run without tool servers; pilot/prod never
                raise
    concurrency = int(os.environ.get("AGENT_WORKERS", "4"))
    pool = make_pool(args.url, min_size=1, max_size=concurrency * 2 + 1)
    if env in ("pilot", "prod"):
        from db.roles import assert_runtime_role

        try:
            assert_runtime_role(pool, "app_runtime")
        except RuntimeError:
            pool.close()
            raise
    stop = threading.Event()
    verify_seconds = audit_verify_seconds()
    close_dossier = configure_dossier(pool, args.url, signer)
    stop_scan = start_scan_loop(pool, verify_seconds)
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
