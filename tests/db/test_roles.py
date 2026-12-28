"""Least-privilege roles: mcp_reader is read-only on a narrow set; app_runtime has no DDL."""

from __future__ import annotations

import secrets
from collections.abc import Iterator

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.errors import InsufficientPrivilege, ReadOnlySqlTransaction

from scripts.provision_db_roles import provision

REFUSED = (InsufficientPrivilege, ReadOnlySqlTransaction)


def _login_url(database_url: str, login: str, password: str) -> str:
    return make_conninfo(database_url, user=login, password=password)


@pytest.fixture
def make_login(database_url, pg_pool) -> Iterator:
    made: list[str] = []

    def make(group: str) -> str:
        login = f"{group}_t_{secrets.token_hex(4)}"
        password = secrets.token_urlsafe(24)
        provision(database_url, login=login, member_of=group, password=password)
        made.append(login)
        return _login_url(database_url, login, password)

    yield make
    with psycopg.connect(database_url, autocommit=True) as conn:
        for login in made:
            ident = sql.Identifier(login)
            conn.execute(sql.SQL("DROP OWNED BY {}").format(ident))
            conn.execute(sql.SQL("DROP ROLE {}").format(ident))


def _refused(url: str, statement: str) -> None:
    with psycopg.connect(url, autocommit=True) as conn, pytest.raises(REFUSED):
        conn.execute(statement)


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO src_vendors (vendor_id) VALUES ('x')",
        "UPDATE documents SET doc_id = doc_id",
        "DELETE FROM document_pages",
        "SELECT * FROM audit_log",
        "SELECT state FROM cases",
        "SELECT * FROM case_notes",
        "CREATE TABLE x (a int)",
    ],
)
def test_mcp_reader_refused(make_login, statement):
    _refused(make_login("mcp_reader"), statement)


def test_mcp_reader_allowed(make_login, clean_db):
    url = make_login("mcp_reader")
    with psycopg.connect(url) as conn:
        assert conn.execute("SELECT count(*) FROM src_payments").fetchone()[0] == 0
        conn.execute("SELECT finding FROM cases").fetchall()
        conn.execute("SELECT case_id, finding FROM cases").fetchall()
        conn.execute("SELECT count(*) FROM documents").fetchone()
        conn.execute("SELECT count(*) FROM document_pages").fetchone()
        assert conn.execute("SHOW default_transaction_read_only").fetchone()[0] == "on"


def test_app_runtime_restrictions_and_dml(make_login, clean_db):
    url = make_login("app_runtime")
    for statement in (
        "UPDATE audit_log SET actor = actor",
        "DELETE FROM audit_log",
        "CREATE TABLE x (a int)",
        "DELETE FROM schema_migrations",
        "UPDATE schema_migrations SET version = version",
        "DROP TABLE case_notes",
    ):
        _refused(url, statement)
    with psycopg.connect(url) as conn:
        conn.execute("SELECT count(*) FROM audit_log").fetchone()
        conn.execute("SELECT count(*) FROM schema_migrations").fetchone()
        conn.execute("UPDATE audit_head SET seq = seq")
        conn.rollback()
        assert conn.execute("SHOW default_transaction_read_only").fetchone()[0] == "off"


def test_app_runtime_may_write_case_notes(make_login, clean_db):
    url = make_login("app_runtime")
    with psycopg.connect(url) as conn:
        conn.execute(
            "INSERT INTO cases (case_id, finding, state) VALUES ('c1', '{}', 'new')"
        )
        conn.execute(
            "INSERT INTO case_notes (case_id, author, created_at, text) "
            "VALUES ('c1', 'a', now(), 'n')"
        )
        conn.rollback()
