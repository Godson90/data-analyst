"""Human review: per-claim verifications, versioned workpaper edits, independence statements,
supervisory review notes and referral approvals.

All are append-only, except that a review note may gain its resolution once. Functions taking a
pool join the caller's bound transaction (see db.tx.bound) when there is one; those taking a
connection run inside a CaseStore mutation, under the case row lock. Either way the change and
its audit record commit together.
"""

from __future__ import annotations

import difflib
from contextlib import nullcontext

from psycopg.types.json import Jsonb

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


# --- supervisory review (T6, T7): independence, review notes, referral approvals ----------

PARTIES_MAX = 50


def has_independence(pool, case_id: str, user_id: str) -> bool:
    """Statements are append-only, so a check before the change cannot go stale."""
    with _conn(pool) as conn:
        return conn.execute(
            "SELECT 1 FROM independence_statements WHERE case_id = %s AND user_id = %s",
            (case_id, user_id)).fetchone() is not None


def add_independence(pool, *, case_id, user_id, statement, parties_checked) -> bool:
    """Insert the statement; False if this user already recorded one on this case."""
    with _conn(pool) as conn:
        return conn.execute(
            "INSERT INTO independence_statements (case_id, user_id, statement, parties_checked)"
            " VALUES (%s, %s, %s, %s) ON CONFLICT (case_id, user_id) DO NOTHING RETURNING 1",
            (case_id, user_id, statement, Jsonb(list(parties_checked)))).fetchone() is not None


def add_review_note(conn, *, case_id, run_id, author, body) -> int:
    return conn.execute(
        "INSERT INTO review_notes (case_id, run_id, author, body) VALUES (%s, %s, %s, %s)"
        " RETURNING id", (case_id, run_id, author, body)).fetchone()["id"]


def lock_review_note(conn, case_id: str, note_id: int) -> dict | None:
    return conn.execute(
        "SELECT id, author, resolution FROM review_notes WHERE id = %s AND case_id = %s"
        " FOR UPDATE", (note_id, case_id)).fetchone()


def resolve_review_note(conn, *, note_id, resolution, resolved_by) -> None:
    conn.execute(
        "UPDATE review_notes SET resolution = %s, resolved_by = %s, resolved_at = now()"
        " WHERE id = %s AND resolution IS NULL", (resolution, resolved_by, note_id))


def has_unresolved_notes(conn, case_id: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM review_notes WHERE case_id = %s AND resolution IS NULL LIMIT 1",
        (case_id,)).fetchone() is not None


def has_verified(conn, case_id: str, user_id: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM claim_verifications WHERE case_id = %s AND verifier = %s LIMIT 1",
        (case_id, user_id)).fetchone() is not None


def has_approved(conn, case_id: str, user_id: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM referral_approvals WHERE case_id = %s AND approver = %s",
        (case_id, user_id)).fetchone() is not None


def an_approver_verified(conn, case_id: str) -> bool:
    """Whether anyone who already approved the referral has verified a claim on the case."""
    return conn.execute(
        "SELECT 1 FROM referral_approvals a JOIN claim_verifications v"
        " ON v.case_id = a.case_id AND v.verifier = a.approver WHERE a.case_id = %s LIMIT 1",
        (case_id,)).fetchone() is not None


def add_referral_approval(conn, case_id: str, approver: str) -> None:
    conn.execute("INSERT INTO referral_approvals (case_id, approver) VALUES (%s, %s)",
                 (case_id, approver))


def review_state(pool, case_id: str) -> dict:
    """Review notes, independence statements and referral approvals for the case detail."""
    with _conn(pool) as conn:
        notes = conn.execute(
            "SELECT id, run_id, author, body, created_at, resolution, resolved_by, resolved_at"
            " FROM review_notes WHERE case_id = %s ORDER BY id", (case_id,)).fetchall()
        indep = conn.execute(
            "SELECT user_id, statement, parties_checked, created_at FROM independence_statements"
            " WHERE case_id = %s ORDER BY created_at, user_id", (case_id,)).fetchall()
        approvals = conn.execute(
            "SELECT approver, created_at FROM referral_approvals WHERE case_id = %s"
            " ORDER BY created_at, approver", (case_id,)).fetchall()
    return {
        "review_notes": [{**dict(n), "run_id": None if n["run_id"] is None else str(n["run_id"])}
                         for n in notes],
        "independence": [dict(r) for r in indep],
        "referral_approvals": [dict(r) for r in approvals],
    }
