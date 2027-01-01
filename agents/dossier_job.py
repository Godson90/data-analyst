"""The ``dossier`` job: runs the pipeline graph for one agent run, classifies failures and
writes the run lifecycle audit (``dossier_run_succeeded`` / ``dossier_run_failed``)."""

from __future__ import annotations

import logging

from psycopg.types.json import Jsonb

from agents.agent_loop import AgentLoopLimit
from agents.gateway import (
    BudgetExceeded,
    DailyCapReached,
    ModelCallsDisabled,
    ModelRefusal,
)
from agents.pipeline import PipelineDeps, build_graph, run_input
from agents.pipeline import provenance as agent_provenance
from agents.providers import ReplayMiss
from agents.queue import Job
from api.audit import AuditLog
from api.cases import CaseStore
from db.tx import bound

log = logging.getLogger(__name__)

WORKER_ACTOR = "system:dossier-worker"
MAX_ATTEMPTS = 3
TERMINAL: tuple[tuple[type[Exception], str], ...] = (
    (BudgetExceeded, "budget exceeded"),
    (DailyCapReached, "daily cap reached"),
    (ModelCallsDisabled, "model calls are disabled"),
    (ModelRefusal, "model declined the request"),
    (ReplayMiss, "recording missing"),
    (AgentLoopLimit, "agent did not finish"),
)
RETRIES_EXHAUSTED = "run failed after retries"
WORKER_GONE = "worker stopped responding"


def record_failure(pool, audit: AuditLog, run_id: str, error: str) -> bool:
    """Mark the run failed and audit it once; never for a run that already has a dossier."""
    with pool.connection() as conn:
        # Lock the run row first so the dossier check below sees a concurrent _store's commit.
        conn.execute("SELECT 1 FROM agent_runs WHERE run_id = %s FOR UPDATE", (run_id,))
        row = conn.execute(
            "UPDATE agent_runs SET error = %s, updated_at = now(), finished_at = now()"
            " WHERE run_id = %s"
            " AND error IS NULL AND NOT EXISTS (SELECT 1 FROM dossiers WHERE run_id = %s)"
            " RETURNING case_id",
            (error, run_id, run_id),
        ).fetchone()
        if row is None:
            return False
        with bound(conn):
            audit.append(WORKER_ACTOR, "dossier_run_failed", row["case_id"],
                         {"outcome": 200, "run_id": run_id, "error": error})
    return True


def record_expired(pool, audit: AuditLog, job_row: dict) -> None:
    """``claim(on_expired_final=...)`` hook: the worker died on the final attempt."""
    payload = job_row.get("payload") or {}
    if job_row.get("kind") == "dossier" and payload.get("run_id"):
        record_failure(pool, audit, str(payload["run_id"]), WORKER_GONE)


class DuplicateClaimIds(ValueError):
    pass


def assert_unique_claim_ids(dossier: dict) -> None:
    ids = [c["id"] for s in dossier["sections"] for c in s["claims"]]
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    if dupes:
        raise DuplicateClaimIds(f"duplicate claim ids in dossier: {dupes}")


def _store(pool, audit: AuditLog, run_id: str, case_id: str, dossier: dict) -> bool:
    """Insert the dossier and audit success, atomically, only while the run has no recorded
    error (the run row is locked, so ``record_failure`` cannot interleave)."""
    assert_unique_claim_ids(dossier)
    with pool.connection() as conn:
        run = conn.execute(
            "SELECT tokens_used, error FROM agent_runs WHERE run_id = %s FOR UPDATE", (run_id,)
        ).fetchone()
        if run is None or run["error"] is not None:
            log.warning("run %s has a recorded failure; dossier not stored", run_id)
            return False
        tokens = run["tokens_used"]
        inserted = conn.execute(
            "INSERT INTO dossiers (run_id, case_id, body, workpaper_md) VALUES (%s, %s, %s, %s)"
            " ON CONFLICT (run_id) DO NOTHING RETURNING run_id",
            (run_id, case_id, Jsonb(dossier), dossier["workpaper_md"]),
        ).fetchone()
        if inserted is not None:
            conn.execute(
                "UPDATE agent_runs SET finished_at = now() WHERE run_id = %s", (run_id,)
            )
            with bound(conn):
                audit.append(WORKER_ACTOR, "dossier_run_succeeded", case_id,
                             {"outcome": 200, "run_id": run_id, "tokens": int(tokens)})
        return inserted is not None


def record_provenance(pool, run_id: str) -> None:
    """Stamp the prompts and models of this worker's image on the run, once: a retry or a
    resume (possibly on a newer image) keeps the first value."""
    with pool.connection() as conn:
        conn.execute(
            "UPDATE agent_runs SET provenance = %s WHERE run_id = %s AND provenance IS NULL",
            (Jsonb(agent_provenance()), run_id),
        )


def run_dossier(job: Job, deps: PipelineDeps) -> None:
    run_id = str(job.payload["run_id"])
    pool = deps.pool
    with pool.connection() as conn:
        run = conn.execute(
            "SELECT case_id, error, EXISTS (SELECT 1 FROM dossiers d WHERE d.run_id = r.run_id)"
            " AS done FROM agent_runs r WHERE run_id = %s",
            (run_id,),
        ).fetchone()
    if run is None:
        log.warning("dossier job %s names unknown run %s", job.id, run_id)
        return
    if run["error"] is not None or run["done"]:
        return
    case_id = run["case_id"]
    record_provenance(pool, run_id)
    config = {"configurable": {"thread_id": run_id}}
    graph = build_graph(deps, deps.checkpointer)
    try:
        if deps.checkpointer.get_tuple(config) is None:
            case = CaseStore(pool).get(case_id)
            if case is None:
                raise LookupError(f"case {case_id} not found")
            start = {"run_id": run_id, "case_id": case_id, "finding": run_input(case.finding)}
            state = graph.invoke(start, config)
        else:
            state = graph.invoke(None, config)  # resume: completed nodes are not re-run
    except Exception as exc:
        for kind, message in TERMINAL:
            if isinstance(exc, kind):
                record_failure(pool, deps.audit, run_id, message)
                return
        if job.attempts >= MAX_ATTEMPTS:
            record_failure(pool, deps.audit, run_id, RETRIES_EXHAUSTED)
        raise
    _store(pool, deps.audit, run_id, case_id, state["dossier"])
