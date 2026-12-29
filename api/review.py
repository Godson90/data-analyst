"""Human review of a dossier: per-claim verifications and versioned workpaper edits.

Both tables are append-only. Every function joins the caller's bound transaction (see
db.tx.bound) when there is one, so the change and its audit record commit together.
"""

from __future__ import annotations

import difflib
from contextlib import nullcontext

from db.tx import current_connection

VERDICTS = ("agree", "disagree", "could_not_trace")
WORKPAPER_MAX = 100_000


def _conn(pool):
    """The bound connection if any, else a pooled one (callers use it as a context manager)."""
    bound = current_connection.get()
    if bound is not None:
        return nullcontext(bound)
    return pool.connection()


def dossier_claim_ids(dossier: dict | None) -> set[str]:
    if dossier is None:
        return set()
    return {c["id"] for s in dossier["sections"] for c in s.get("claims", []) if "id" in c}


def add_verification(pool, *, run_id, case_id, claim_id, verifier, verdict, note) -> None:
    with _conn(pool) as conn:
        conn.execute(
            "INSERT INTO claim_verifications (run_id, case_id, claim_id, verifier, verdict, note)"
            " VALUES (%s, %s, %s, %s, %s, %s)",
            (run_id, case_id, claim_id, verifier, verdict, note))


def verifications_by_claim(pool, run_id) -> dict[str, list[dict]]:
    """Latest verification per (claim, verifier), newest first."""
    with pool.connection() as conn:
        rows = conn.execute(
            "SELECT claim_id, verifier, verdict, note, created_at FROM ("
            " SELECT DISTINCT ON (claim_id, verifier) claim_id, verifier, verdict, note,"
            "  created_at, id FROM claim_verifications WHERE run_id = %s"
            "  ORDER BY claim_id, verifier, created_at DESC, id DESC) latest"
            " ORDER BY created_at DESC, id DESC", (run_id,)).fetchall()
    out: dict[str, list[dict]] = {}
    for r in rows:
        out.setdefault(r["claim_id"], []).append(
            {k: r[k] for k in ("verifier", "verdict", "note", "created_at")})
    return out


def add_workpaper_version(pool, *, run_id, case_id, author, body_md) -> None:
    with _conn(pool) as conn:
        conn.execute(
            "INSERT INTO workpaper_versions (run_id, case_id, author, body_md)"
            " VALUES (%s, %s, %s, %s)", (run_id, case_id, author, body_md))


def workpaper_view(pool, run_id, ai_draft: str) -> dict:
    with pool.connection() as conn:
        rows = conn.execute(
            "SELECT id, author, body_md, created_at FROM workpaper_versions"
            " WHERE run_id = %s ORDER BY id DESC", (run_id,)).fetchall()
    versions = [dict(r) for r in rows]
    current = versions[0]["body_md"] if versions else ai_draft
    diff = "".join(difflib.unified_diff(
        ai_draft.splitlines(keepends=True), current.splitlines(keepends=True),
        fromfile="ai_draft", tofile="current"))
    return {"ai_draft": ai_draft, "current": current, "versions": versions, "diff": diff}
