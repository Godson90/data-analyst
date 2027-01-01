"""Pilot database bootstrap job: migrate, then map each service identity to its group role.

    python -m scripts.bootstrap_db --url URL --principals JSON

``JSON`` is ``[{"login": "id-saa-pilot-api", "object_id": "<guid>", "member_of": "app_runtime"}]``.
Runs under the Postgres Entra administrator (``DATABASE_ENTRA_AUTH=1``) with ``APP_ENV=pilot``
(or ``prod``); any other value, including dev or unset, is refused. Idempotent.
"""

from __future__ import annotations

import argparse
import json
import os
from collections.abc import Callable

from langgraph.checkpoint.postgres import PostgresSaver
from psycopg.rows import dict_row

from db.migrate import migrate
from db.pool import connect, make_pool
from scripts import provision_db_roles


def require_job_env() -> str:
    """Pilot jobs run only with APP_ENV exactly ``pilot`` or ``prod`` (never dev, unset or other)."""
    env = os.environ.get("APP_ENV")
    if env not in ("pilot", "prod"):
        raise SystemExit(f"APP_ENV must be pilot or prod for this job, got {env!r}")
    return env


def _check(principals: object) -> list[dict]:
    if not isinstance(principals, list):
        raise SystemExit("--principals must be a JSON list")
    for i, p in enumerate(principals):
        if not isinstance(p, dict):
            raise SystemExit(f"principal {i}: expected an object")
        for field in ("login", "object_id", "member_of"):
            if not isinstance(p.get(field), str) or not p[field]:
                raise SystemExit(f"principal {i}: {field} must be a non-empty string")
        if p["member_of"] not in provision_db_roles.GROUPS:
            raise SystemExit(
                f"principal {p['login']!r}: member_of must be one of "
                f"{provision_db_roles.GROUPS}")
    return principals


def create_checkpoint_tables(url: str) -> None:
    """Create the LangGraph checkpoint tables as the admin. The runtime logins have no DDL, so
    the worker only verifies them (``agents.pipeline.make_checkpointer``). The tables are owned
    by this admin, the same role whose ``ALTER DEFAULT PRIVILEGES`` in migration 0012 grants
    ``app_runtime`` DML on every table created later. Idempotent."""
    with connect(url, autocommit=True, prepare_threshold=0, row_factory=dict_row) as conn:
        PostgresSaver(conn).setup()


def bootstrap(url: str, principals: list[dict], *,
              provision: Callable[..., None] = provision_db_roles.provision) -> list[str]:
    """Validate, migrate, create the checkpoint tables, provision every principal; return one output line per principal."""
    principals = _check(principals)
    pool = make_pool(url, min_size=1, max_size=2)
    try:
        migrate(pool)
    finally:
        pool.close()
    create_checkpoint_tables(url)
    lines = []
    for p in principals:
        provision(url, login=p["login"], member_of=p["member_of"],
                  entra_principal=p["object_id"])
        lines.append(f"provisioned {p['login']} in {p['member_of']}")
    return lines


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--url", required=True)
    ap.add_argument("--principals", required=True, help="JSON list of principals")
    args = ap.parse_args(argv)
    require_job_env()
    try:
        principals = json.loads(args.principals)
    except json.JSONDecodeError as exc:
        raise SystemExit(f"--principals is not valid JSON: {exc.msg}") from exc
    for line in bootstrap(args.url, principals):
        print(line)


if __name__ == "__main__":
    main()
