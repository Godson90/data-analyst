"""Audit integrity check after a load test.

``python -m loadtest.check --url DATABASE_URL --requests-file requests.json`` exits 0 only if
the hash chain verifies (full rescan), ``seq`` runs 1..N without gaps, and the number of audit
rows equals ``audited_requests`` from the locustfile (plus ``--baseline`` rows written before
the test; seeding writes none). ``--url`` is the Postgres URL the API ran against.

Request-driven rows include 202 dossier run requests and their 409/429 refusals: every API
response below 500 is one row. The dossier worker also writes rows (actors ``agent:*`` and
``system:*``: model and tool calls, run outcomes); they are not requests, so they are excluded
from the match and reported separately as ``agent_rows``. Human actor ids are the token ``oid``
claim (``api/auth.py``, ``Principal.user_id``); the dev and load-test ids never use the
``agent:`` or ``system:`` prefixes, which belong to the worker and the model gateway.

The worker rows are verified independently: the number of ``system:dossier-worker`` rows with
action ``dossier_run_succeeded`` or ``dossier_run_failed`` must equal the number of
``agent_runs`` rows that have a ``job_id`` (every enqueued run ended exactly once).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from api.audit import AuditLog
from db.pool import make_pool


def check(url: str, requests_file: Path, baseline: int = 0) -> tuple[bool, str]:
    expected = json.loads(requests_file.read_text())["audited_requests"] + baseline
    pool = make_pool(url, min_size=1, max_size=2)
    try:
        audit = AuditLog(pool)
        verified, bad = audit.verify(force=True)
        with pool.connection() as conn:
            row = conn.execute(
                "SELECT count(*) AS n, min(seq) AS lo, max(seq) AS hi,"
                " count(*) FILTER (WHERE actor LIKE 'agent:%%' OR actor LIKE 'system:%%')"
                " AS agent_rows FROM audit_log"
            ).fetchone()
            ends = conn.execute(
                "SELECT count(*) AS n FROM audit_log WHERE actor = 'system:dossier-worker'"
                " AND action IN ('dossier_run_succeeded', 'dossier_run_failed')"
            ).fetchone()["n"]
            jobs = conn.execute(
                "SELECT count(*) AS n FROM agent_runs WHERE job_id IS NOT NULL"
            ).fetchone()["n"]
        rows, lo, hi = row["n"], row["lo"], row["hi"]
        agent_rows = row["agent_rows"]
        ended = ends == jobs
        gap_free = rows == 0 or (lo == 1 and hi == rows)
        counted = rows - agent_rows == expected
        ok = verified and gap_free and counted and ended
        msg = (f"audit check {'PASS' if ok else 'FAIL'}: verify={'ok' if verified else f'bad@{bad}'} "
               f"rows={rows} agent_rows={agent_rows} seq={lo}..{hi} gap_free={gap_free} "
               f"expected_audited_requests={expected} match={counted} "
               f"worker_run_outcomes={ends} agent_runs_with_job={jobs} outcomes_match={ended}")
        return ok, msg
    finally:
        pool.close()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--url", required=True, help="Postgres URL of the load-test database")
    ap.add_argument("--requests-file", required=True, type=Path)
    ap.add_argument("--baseline", type=int, default=0, help="audit rows present before the test")
    args = ap.parse_args(argv)
    ok, msg = check(args.url, args.requests_file, args.baseline)
    print(msg)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
