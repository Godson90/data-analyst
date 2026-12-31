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
def test_mcp_reader_refused_by_privileges(make_login, statement):
    """The read-only flag is session-overridable, so prove the grants themselves refuse."""
    url = make_login("mcp_reader")
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("SET default_transaction_read_only = off")
        with pytest.raises(InsufficientPrivilege):
            conn.execute(statement)


def test_mcp_reader_session_is_read_only_by_default(make_login):
    url = make_login("mcp_reader")
    with psycopg.connect(url, autocommit=True) as conn, pytest.raises(ReadOnlySqlTransaction):
        conn.execute("CREATE TEMP TABLE t (a int)")


def test_mcp_reader_holds_no_write_or_create_privilege(pg_pool):
    with pg_pool.connection() as conn:
        tables = [
            r["tablename"]
            for r in conn.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'public' "
                "AND (tablename LIKE 'src\\_%' OR tablename IN ('documents', 'document_pages'))"
            )
        ]
        assert tables
        for t in tables:
            row = conn.execute(
                "SELECT has_table_privilege('mcp_reader', %s, 'INSERT,UPDATE,DELETE,TRUNCATE') AS w",
                (t,),
            ).fetchone()
            assert row["w"] is False, t
        row = conn.execute(
            "SELECT has_schema_privilege('mcp_reader', 'public', 'CREATE') AS c"
        ).fetchone()
        assert row["c"] is False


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


@pytest.mark.parametrize("table", ["claim_verifications", "workpaper_versions"])
def test_review_tables_append_only_for_app_runtime(make_login, clean_db, table):
    url = make_login("app_runtime")
    _refused(url, f"UPDATE {table} SET case_id = case_id")
    _refused(url, f"DELETE FROM {table}")
    with psycopg.connect(url) as conn:
        conn.execute(f"SELECT count(*) FROM {table}").fetchone()


@pytest.mark.parametrize("table", ["claim_verifications", "workpaper_versions"])
def test_mcp_reader_has_no_access_to_review_tables(make_login, table):
    _refused(make_login("mcp_reader"), f"SELECT * FROM {table}")


@pytest.mark.parametrize("table", ["independence_statements", "referral_approvals"])
def test_referral_and_independence_tables_append_only_for_app_runtime(make_login, clean_db, table):
    url = make_login("app_runtime")
    _refused(url, f"UPDATE {table} SET case_id = case_id")
    _refused(url, f"DELETE FROM {table}")
    with psycopg.connect(url) as conn:
        conn.execute(f"SELECT count(*) FROM {table}").fetchone()


def test_review_notes_only_resolution_columns_updatable(make_login, clean_db):
    url = make_login("app_runtime")
    for col in ("body", "author", "case_id", "created_at", "run_id"):
        _refused(url, f"UPDATE review_notes SET {col} = {col}")
    _refused(url, "DELETE FROM review_notes")
    with psycopg.connect(url) as conn:
        conn.execute("INSERT INTO review_notes (case_id, author, body) VALUES ('c1', 'q', 'n')")
        conn.execute("UPDATE review_notes SET resolution = 'done', resolved_by = 'a',"
                     " resolved_at = now() WHERE case_id = 'c1'")
        conn.rollback()


@pytest.mark.parametrize("table", ["review_notes", "independence_statements", "referral_approvals"])
def test_mcp_reader_has_no_access_to_referral_tables(make_login, table):
    _refused(make_login("mcp_reader"), f"SELECT * FROM {table}")


# --- start-up self-check (db.roles.assert_runtime_role) ---


def _check(url: str, group: str, **kw) -> None:
    from db.pool import make_pool
    from db.roles import assert_runtime_role

    pool = make_pool(make_conninfo(url, **kw), min_size=1, max_size=1)
    try:
        assert_runtime_role(pool, group)
    finally:
        pool.close()


def test_owner_refused(database_url):
    with pytest.raises(RuntimeError, match="superuser"):
        _check(database_url, "app_runtime")


def test_app_runtime_member_ok(make_login):
    _check(make_login("app_runtime"), "app_runtime")


def test_mcp_reader_member_ok(make_login):
    _check(make_login("mcp_reader"), "mcp_reader")


def test_wrong_group_refused(make_login):
    with pytest.raises(RuntimeError, match="not a member of mcp_reader"):
        _check(make_login("app_runtime"), "mcp_reader")


def test_reader_must_be_read_only(database_url, make_login):
    """A login whose role config lacks default_transaction_read_only=on is refused, whatever the
    connection options say (the DSN option made the old session-level check vacuous)."""
    from psycopg.conninfo import conninfo_to_dict

    url = make_login("mcp_reader")
    login = conninfo_to_dict(url)["user"]
    _check(url, "mcp_reader")  # configured: accepted
    with psycopg.connect(database_url, autocommit=True) as conn:
        conn.execute(sql.SQL("ALTER ROLE {} RESET default_transaction_read_only")
                     .format(sql.Identifier(login)))
    with pytest.raises(RuntimeError, match="read only"):
        _check(url, "mcp_reader", options="-c default_transaction_read_only=on")
