"""Model kill switch (S4): one row in ``runtime_settings``, read on every model call.

A missing row means model calls are enabled. Changing it needs no redeploy: an operator
runs ``python -m agents.kill_switch off --reason "..."`` or an admin uses the API.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import sys

from psycopg.types.json import Jsonb

from api.audit import AuditLog
from api.text import validate_reason
from db.pool import make_pool
from db.tx import bound

KEY = "model_calls_enabled"
OPERATOR_ACTOR = "system:operator"
AUDIT_TARGET = "model-calls"


def model_calls_enabled(pool) -> tuple[bool, str | None]:
    """(enabled, reason). One indexed primary-key SELECT."""
    with pool.connection() as conn:
        row = conn.execute("SELECT value FROM runtime_settings WHERE key = %s", (KEY,)).fetchone()
    if row is None:
        return True, None
    value = row["value"]
    return bool(value.get("enabled", True)), value.get("reason")


def set_model_calls(pool, audit: AuditLog, *, enabled: bool, actor: str, reason: str) -> None:
    """Write the setting and its ``model_kill_switch`` audit record in one transaction."""
    reason = validate_reason(reason)
    with pool.connection() as conn, bound(conn):
        conn.execute(
            "INSERT INTO runtime_settings (key, value, updated_by, updated_at)"
            " VALUES (%s, %s, %s, now())"
            " ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value,"
            " updated_by = EXCLUDED.updated_by, updated_at = EXCLUDED.updated_at",
            (KEY, Jsonb({"enabled": enabled, "reason": reason}), actor),
        )
        audit.append(
            actor, "model_kill_switch", AUDIT_TARGET,
            {"outcome": 200, "enabled": enabled, "reason": reason,
             "reason_sha256": hashlib.sha256(reason.encode("utf-8")).hexdigest()},
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Turn model calls on or off.")
    parser.add_argument("state", choices=["on", "off"])
    parser.add_argument("--reason", required=True)
    parser.add_argument("--url", default=os.environ.get("DATABASE_URL"))
    args = parser.parse_args(argv)
    if not args.url:
        parser.error("--url or DATABASE_URL is required")
    try:
        validate_reason(args.reason)
    except ValueError as exc:
        parser.error(str(exc))
    pool = make_pool(args.url, min_size=1, max_size=2)
    try:
        set_model_calls(pool, AuditLog(pool), enabled=args.state == "on",
                        actor=OPERATOR_ACTOR, reason=args.reason)
    finally:
        pool.close()
    print(f"model calls are now {'enabled' if args.state == 'on' else 'disabled'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
