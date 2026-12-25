"""Apply db/migrations/NNNN_<name>.sql in order, recording each in schema_migrations."""

from __future__ import annotations

import argparse
from pathlib import Path

from psycopg_pool import ConnectionPool

from db.pool import make_pool

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
ADVISORY_LOCK_ID = 7262001


def migrate(pool: ConnectionPool) -> list[str]:
    """Apply pending migrations; return the versions newly applied."""
    applied_now: list[str] = []
    with pool.connection() as conn:
        # Session-level lock: held across the per-migration commits below.
        conn.execute("SELECT pg_advisory_lock(%s)", (ADVISORY_LOCK_ID,))
        try:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations ("
                "version text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
            )
            conn.commit()
            done = {r["version"] for r in conn.execute("SELECT version FROM schema_migrations")}
            for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
                version = path.name.split("_", 1)[0]
                if version in done:
                    continue
                conn.execute(path.read_text())
                conn.execute("INSERT INTO schema_migrations (version) VALUES (%s)", (version,))
                conn.commit()
                applied_now.append(version)
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.execute("SELECT pg_advisory_unlock(%s)", (ADVISORY_LOCK_ID,))
            conn.commit()
    return applied_now


def main() -> None:
    parser = argparse.ArgumentParser(description="Apply database migrations.")
    parser.add_argument("--url", required=True)
    args = parser.parse_args()
    pool = make_pool(args.url, min_size=1, max_size=1)
    try:
        applied = migrate(pool)
    finally:
        pool.close()
    print("applied: " + (", ".join(applied) if applied else "none"))


if __name__ == "__main__":
    main()
