from __future__ import annotations

import pytest

from agents.run_token import InvalidRunToken, mint, verify
from mcp_servers.scope import UnknownCase, load_scope

SECRET = b"unit-test-secret"


def test_token_roundtrip():
    tok = mint("c" * 64, "run-1", secret=SECRET, now=1000.0)
    scope = verify(tok, secret=SECRET, now=1100.0)
    assert (scope.case_id, scope.run_id) == ("c" * 64, "run-1")


def test_expired_token_rejected():
    tok = mint("c" * 64, "run-1", secret=SECRET, ttl_seconds=60, now=1000.0)
    verify(tok, secret=SECRET, now=1059.0)
    with pytest.raises(InvalidRunToken):
        verify(tok, secret=SECRET, now=1060.0)


def test_tampered_token_rejected():
    tok = mint("c" * 64, "run-1", secret=SECRET, now=1000.0)
    body, sig = tok.split(".")
    other = mint("d" * 64, "run-1", secret=SECRET, now=1000.0).split(".")[0]
    for bad in (f"{other}.{sig}", f"{body}.{sig[:-2]}AA", body, "", "a.b.c", "!!.!!"):
        with pytest.raises(InvalidRunToken):
            verify(bad, secret=SECRET, now=1100.0)
    with pytest.raises(InvalidRunToken):
        verify(tok, secret=b"another-secret", now=1100.0)


def test_scope_from_dup_pay_case(world):
    f = world.dup_case()
    s = load_scope(world.pool, f.finding_id)
    pays = {e for e in f.evidence_ids if not e.startswith(("vendor:", "employee:", "exclusion:"))}
    assert pays and s.payment_ids == pays
    with world.pool.connection() as conn:
        vendors = {
            r["vendor_id"]
            for r in conn.execute(
                "SELECT vendor_id FROM src_payments WHERE payment_id = ANY(%s)", (sorted(pays),)
            )
        }
        docs = {
            r["doc_id"]
            for r in conn.execute(
                "SELECT doc_id FROM documents WHERE payment_id = ANY(%s)", (sorted(pays),)
            )
        }
    assert s.vendor_ids == vendors and len(vendors) == 1
    assert s.doc_ids == docs and docs
    assert s.employee_ids == frozenset()
    assert s.first_pay_date <= s.last_pay_date


def test_scope_vend_emp_has_vendor_and_employee(world):
    f = next(x for x in world.findings if x.rule_id == "VEND_EMP")
    s = load_scope(world.pool, f.finding_id)
    assert s.vendor_ids and s.employee_ids


def test_unknown_case(world):
    with pytest.raises(UnknownCase):
        load_scope(world.pool, "0" * 64)


def test_load_scope_runs_as_mcp_reader(world, database_url):
    """load_scope needs only the mcp_reader grants (cases.finding, src_*, documents)."""
    import secrets

    import psycopg
    from psycopg import sql
    from psycopg.conninfo import make_conninfo

    from db.pool import make_pool
    from scripts.provision_db_roles import provision

    login, password = f"mcp_reader_t_{secrets.token_hex(4)}", secrets.token_urlsafe(24)
    provision(database_url, login=login, member_of="mcp_reader", password=password)
    pool = make_pool(make_conninfo(database_url, user=login, password=password), max_size=2)
    try:
        f = world.dup_case()
        assert load_scope(pool, f.finding_id) == load_scope(world.pool, f.finding_id)
        with pytest.raises(UnknownCase):
            load_scope(pool, "no-such-case")
    finally:
        pool.close()
        with psycopg.connect(database_url, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(login)))
            conn.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(login)))


def test_mcp_dsn_requires_url_and_forces_read_only():
    from mcp_servers.common import mcp_dsn

    with pytest.raises(SystemExit):
        mcp_dsn({})
    with pytest.raises(SystemExit):
        mcp_dsn({"DATABASE_URL": "postgresql://u:p@h/db"})  # the API's URL is not accepted
    dsn = mcp_dsn({"MCP_DATABASE_URL": "postgresql://u:p@h/db"})
    assert "default_transaction_read_only=on" in dsn
