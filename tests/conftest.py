"""Shared Postgres fixtures: session pool on the audit_test database, per-test clean state."""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from db.migrate import migrate
from db.pool import make_pool

MISSING_URL_MESSAGE = "DATABASE_URL is not set: start Postgres with 'docker compose up -d db'"
TEST_DB = "audit_test"
GENESIS_HASH = "0" * 64


def _maintenance_url(url: str) -> str:
    return make_conninfo(url, dbname="audit")


@pytest.fixture(scope="session")
def database_url() -> str:
    """URL of the test database; created on the server if absent."""
    url = os.environ.get("DATABASE_URL")
    if not url:
        pytest.fail(MISSING_URL_MESSAGE, pytrace=False)
    name = conninfo_to_dict(url).get("dbname")
    with psycopg.connect(_maintenance_url(url), autocommit=True) as conn:
        exists = conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone()
        if not exists:
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    return url


@pytest.fixture(scope="session")
def pg_pool(database_url: str) -> Iterator:
    pool = make_pool(database_url)
    migrate(pool)
    yield pool
    pool.close()


@pytest.fixture
def clean_db(pg_pool) -> Iterator:
    """Empty every app table and restore the audit head genesis row."""
    with pg_pool.connection() as conn:
        tables = [
            r["tablename"]
            for r in conn.execute(
                "SELECT tablename FROM pg_tables "
                "WHERE schemaname = 'public' AND tablename <> 'schema_migrations'"
            )
        ]
        if tables:
            names = sql.SQL(", ").join(sql.Identifier(t) for t in tables)
            conn.execute(sql.SQL("TRUNCATE {} RESTART IDENTITY CASCADE").format(names))
        conn.execute("INSERT INTO audit_head (id, seq, hash) VALUES (1, 0, %s)", (GENESIS_HASH,))
    yield pg_pool


@pytest.fixture
def tamper(clean_db):
    """``with tamper() as conn:`` a transaction that bypasses the audit_log append-only trigger.

    This is what a privileged attacker (table owner / superuser) can do; tests use it to
    tamper with rows so they can check that ``AuditLog.verify`` notices.
    """

    @contextmanager
    def privileged():
        with clean_db.connection() as conn:
            conn.execute("SET LOCAL session_replication_role = replica")
            yield conn

    return privileged
