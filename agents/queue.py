"""Postgres-backed job queue: leases, retry with backoff, SKIP LOCKED claiming."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta

import psycopg.errors
from psycopg_pool import ConnectionPool

from db.tx import current_connection

log = logging.getLogger(__name__)

LEASE_EXPIRED_ERROR = "lease expired after final attempt"


class ActiveJobExists(Exception):
    """A queued or running job already exists for this (kind, case_id)."""


@dataclass
class Job:
    id: int
    kind: str
    case_id: str | None
    payload: dict
    attempts: int


def backoff(attempts: int) -> timedelta:
    return timedelta(seconds=30 * 2 ** (attempts - 1))


_INSERT = (
    "INSERT INTO jobs (kind, case_id, payload, status) "
    "VALUES (%s, %s, %s::jsonb, 'queued') RETURNING id"
)


def enqueue(pool: ConnectionPool, kind: str, payload: dict, *, case_id: str | None = None) -> int:
    """Insert a queued job. When a connection is bound (``db.tx.bound``) the insert joins the
    caller's transaction (inside a savepoint, so a duplicate leaves it usable)."""
    params = (kind, case_id, json.dumps(payload))
    bound_conn = current_connection.get()
    try:
        if bound_conn is not None:
            if bound_conn.info.transaction_status == psycopg.pq.TransactionStatus.IDLE:
                bound_conn.execute("SELECT 1")  # open the caller's transaction, not our own
            with bound_conn.transaction():  # a savepoint inside the caller's transaction
                row = bound_conn.execute(_INSERT, params).fetchone()
        else:
            with pool.connection() as conn:
                row = conn.execute(_INSERT, params).fetchone()
    except psycopg.errors.UniqueViolation as exc:
        raise ActiveJobExists(f"active {kind} job exists for case {case_id}") from exc
    return row["id"]


def claim(
    pool: ConnectionPool,
    *,
    lease_seconds: int = 60,
    on_expired_final: Callable[[dict], None] | None = None,
) -> Job | None:
    """Claim the oldest runnable job in one transaction (FOR UPDATE SKIP LOCKED).

    A running job whose lease expired on its final attempt is marked failed; after that is
    committed ``on_expired_final`` is called with the job row (id, kind, case_id, payload,
    attempts). A hook error is logged and does not stop claiming."""
    with pool.connection() as conn:
        while True:
            row = conn.execute(
                "SELECT id, kind, case_id, payload, attempts, max_attempts, status FROM jobs "
                "WHERE (status = 'queued' AND run_after <= now()) "
                "   OR (status = 'running' AND lease_until < now()) "
                "ORDER BY run_after, id FOR UPDATE SKIP LOCKED LIMIT 1"
            ).fetchone()
            if row is None:
                return None
            if row["status"] == "running" and row["attempts"] >= row["max_attempts"]:
                conn.execute(
                    "UPDATE jobs SET status = 'failed', last_error = %s, lease_until = NULL, "
                    "updated_at = now() WHERE id = %s",
                    (LEASE_EXPIRED_ERROR, row["id"]),
                )
                conn.commit()
                if on_expired_final is not None:
                    try:
                        on_expired_final(dict(row))
                    except Exception:
                        log.exception("on_expired_final failed for job %s", row["id"])
                continue
            job = conn.execute(
                "UPDATE jobs SET status = 'running', attempts = attempts + 1, "
                "lease_until = now() + make_interval(secs => %s), updated_at = now() "
                "WHERE id = %s RETURNING id, kind, case_id, payload, attempts",
                (lease_seconds, row["id"]),
            ).fetchone()
            return Job(**job)


def _guard(job_id: int, attempt: int | None) -> tuple[str, tuple]:
    if attempt is None:
        return "id = %s", (job_id,)
    return "id = %s AND status = 'running' AND attempts = %s", (job_id, attempt)


def heartbeat(
    pool: ConnectionPool, job_id: int, *, lease_seconds: int = 60, attempt: int | None = None
) -> None:
    where, params = _guard(job_id, attempt)
    with pool.connection() as conn:
        conn.execute(
            "UPDATE jobs SET lease_until = now() + make_interval(secs => %s), "
            f"updated_at = now() WHERE {where} AND status = 'running'",
            (lease_seconds, *params),
        )


def complete(pool: ConnectionPool, job_id: int, *, attempt: int | None = None) -> None:
    where, params = _guard(job_id, attempt)
    with pool.connection() as conn:
        conn.execute(
            "UPDATE jobs SET status = 'succeeded', lease_until = NULL, updated_at = now() "
            f"WHERE {where}",
            params,
        )


def fail(pool: ConnectionPool, job_id: int, error: str, *, attempt: int | None = None) -> None:
    """Final failure when attempts are exhausted, otherwise requeue with backoff."""
    where, params = _guard(job_id, attempt)
    with pool.connection() as conn:
        row = conn.execute(
            f"SELECT attempts, max_attempts FROM jobs WHERE {where} FOR UPDATE", params
        ).fetchone()
        if row is None:
            return
        if row["attempts"] >= row["max_attempts"]:
            conn.execute(
                "UPDATE jobs SET status = 'failed', last_error = %s, lease_until = NULL, "
                "updated_at = now() WHERE id = %s",
                (error, job_id),
            )
        else:
            delay = backoff(row["attempts"]).total_seconds()
            conn.execute(
                "UPDATE jobs SET status = 'queued', last_error = %s, lease_until = NULL, "
                "run_after = now() + make_interval(secs => %s), updated_at = now() "
                "WHERE id = %s",
                (error, delay, job_id),
            )
