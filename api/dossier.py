"""Database reads for the dossier API: runs, the newest dossier, documents and steps."""

from __future__ import annotations

import os
import re
from pathlib import Path

DOC_ID_RE = re.compile(r"^D\d{5}$")
DAILY_CAP_DEFAULT = "3000000"
EVAL_REQUESTER = "system:eval"  # eval judge runs: never a case's dossier run
CAP_MESSAGE = "The daily AI usage limit has been reached. Try again after 00:00 UTC."


def daily_cap() -> int:
    return int(os.environ.get("AGENT_DAILY_TOKEN_CAP") or DAILY_CAP_DEFAULT)


def run_status(error: str | None, has_dossier: bool, job_status: str | None) -> str:
    """failed if the run has an error, else succeeded if it has a dossier, else from the job."""
    if error is not None:
        return "failed"
    if has_dossier:
        return "succeeded"
    if job_status == "running":
        return "running"
    if job_status in ("failed", "cancelled"):
        return "failed"
    return "queued"


def latest_run(pool, case_id: str) -> dict | None:
    with pool.connection() as conn:
        r = conn.execute(
            "SELECT r.run_id, r.current_step, r.error, r.created_at, r.updated_at, r.provenance,"
            " j.status AS job_status,"
            " EXISTS (SELECT 1 FROM dossiers d WHERE d.run_id = r.run_id) AS has_dossier"
            " FROM agent_runs r LEFT JOIN jobs j ON j.id = r.job_id"
            " WHERE r.case_id = %s AND r.requested_by <> %s"
            " ORDER BY r.created_at DESC, r.run_id LIMIT 1",
            (case_id, EVAL_REQUESTER),
        ).fetchone()
    if r is None:
        return None
    return {
        "run_id": str(r["run_id"]),
        "status": run_status(r["error"], r["has_dossier"], r["job_status"]),
        "current_step": r["current_step"],
        "error": r["error"],
        "created_at": r["created_at"],
        "updated_at": r["updated_at"],
        "provenance": r["provenance"],
    }


def latest_dossier(pool, case_id: str) -> dict | None:
    with pool.connection() as conn:
        r = conn.execute(
            "SELECT run_id, body, workpaper_md, created_at FROM dossiers"
            " WHERE case_id = %s ORDER BY created_at DESC, run_id LIMIT 1",
            (case_id,),
        ).fetchone()
    if r is None:
        return None
    return {
        "run_id": str(r["run_id"]),
        "created_at": r["created_at"],
        "sections": r["body"].get("sections", []),
        "workpaper_md": r["workpaper_md"],
    }


def case_document_path(pool, evidence_ids: list[str], doc_id: str) -> str | None:
    """Stored path of a document that belongs to one of the case's payments, else None."""
    with pool.connection() as conn:
        r = conn.execute(
            "SELECT path FROM documents WHERE doc_id = %s AND payment_id = ANY(%s)",
            (doc_id, list(evidence_ids)),
        ).fetchone()
    return r["path"] if r else None


def docs_root() -> Path | None:
    configured = os.environ.get("DEV_DOCS_DIR")
    root = Path(configured) if configured else Path("out") / "docs"
    return root.resolve() if root.is_dir() else None


def safe_document_file(stored_path: str) -> Path | None:
    """The stored path resolved, only if it is a regular file inside the docs directory."""
    root = docs_root()
    if root is None:
        return None
    path = Path(stored_path).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        return None
    return path


def run_in_case(pool, case_id: str, run_id: str) -> bool:
    with pool.connection() as conn:
        return conn.execute(
            "SELECT 1 FROM agent_runs WHERE run_id = %s AND case_id = %s", (run_id, case_id)
        ).fetchone() is not None


def run_steps(pool, run_id: str) -> list[dict]:
    with pool.connection() as conn:
        rows = conn.execute(
            "SELECT seq, agent, kind, model, tool, input_tokens, output_tokens, tokens,"
            " outcome, request, response, created_at FROM agent_steps"
            " WHERE run_id = %s ORDER BY seq",
            (run_id,),
        ).fetchall()
    return [dict(r) for r in rows]
