from __future__ import annotations

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from db.migrate import migrate
from db.pool import make_pool

CORE_TABLES = {
    "cases",
    "case_assignees",
    "case_history",
    "case_notes",
    "audit_log",
    "audit_head",
    "schema_migrations",
}


def test_migrate_applies_all_then_nothing(database_url):
    name = "audit_migrate_test"
    admin = make_conninfo(database_url, dbname="audit")
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(name)))
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    try:
        pool = make_pool(make_conninfo(database_url, dbname=name), min_size=1, max_size=2)
        try:
            assert migrate(pool) == ["0001", "0002", "0003", "0004", "0005", "0006", "0007", "0008", "0009", "0010", "0011", "0012", "0013", "0014", "0015", "0016", "0017", "0018"]
            assert migrate(pool) == []
        finally:
            pool.close()
    finally:
        with psycopg.connect(admin, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(name)))


def test_schema_has_core_tables(pg_pool):
    with pg_pool.connection() as conn:
        rows = conn.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
        ).fetchall()
    assert CORE_TABLES <= {r["table_name"] for r in rows}


def test_audit_head_starts_at_genesis(clean_db):
    with clean_db.connection() as conn:
        row = conn.execute("SELECT seq, hash FROM audit_head").fetchone()
    assert (row["seq"], row["hash"]) == (0, "0" * 64)
