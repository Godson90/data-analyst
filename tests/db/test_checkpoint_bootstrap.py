"""Pilot checkpoint tables: created by the bootstrap job (admin), only verified by the worker
(app_runtime has no DDL)."""

from __future__ import annotations

import secrets
from collections.abc import Iterator

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo

from agents.pipeline import checkpoint_pool, make_checkpointer
from scripts.bootstrap_db import bootstrap
from scripts.provision_db_roles import provision


@pytest.fixture
def scratch(database_url) -> Iterator[dict]:
    """A fresh database (no checkpoint tables) and an app_runtime login on it."""
    name = f"audit_cp_{secrets.token_hex(4)}"
    login = f"app_runtime_t_{secrets.token_hex(4)}"
    password = secrets.token_urlsafe(24)
    admin = make_conninfo(database_url, dbname="audit")
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    url = make_conninfo(database_url, dbname=name)
    try:
        yield {"url": url, "login": login, "password": password,
               "login_url": make_conninfo(url, user=login, password=password)}
    finally:
        with psycopg.connect(url, autocommit=True) as conn:
            exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (login,)).fetchone()
            if exists:
                conn.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(login)))
        with psycopg.connect(admin, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))
            conn.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(login)))


def test_pilot_worker_refuses_until_bootstrap_then_checkpoints(scratch, monkeypatch):
    from db.migrate import migrate
    from db.pool import make_pool

    pool = make_pool(scratch["url"])
    try:
        migrate(pool)  # app tables and roles, but no checkpoint tables yet
    finally:
        pool.close()
    provision(scratch["url"], login=scratch["login"], member_of="app_runtime",
              password=scratch["password"])
    monkeypatch.setenv("APP_ENV", "pilot")

    cp = checkpoint_pool(scratch["login_url"])
    try:
        with pytest.raises(RuntimeError, match="bootstrap"):
            make_checkpointer(cp)
    finally:
        cp.close()

    bootstrap(scratch["url"], [], provision=lambda url, **kw: None)

    cp = checkpoint_pool(scratch["login_url"])
    try:
        saver = make_checkpointer(cp)  # verify-only: no DDL as app_runtime
        cfg = {"configurable": {"thread_id": "t1", "checkpoint_ns": ""}}
        checkpoint = {"v": 1, "id": "1ef4f797-8335-6428-8001-8a1503f9b875",
                      "ts": "2024-07-31T20:14:19.804150+00:00", "channel_values": {"k": "v"},
                      "channel_versions": {}, "versions_seen": {}, "pending_sends": []}
        saver.put(cfg, checkpoint, {"source": "input", "step": 0, "parents": {}}, {})
        got = saver.get_tuple(cfg)
        assert got is not None and got.checkpoint["channel_values"] == {"k": "v"}
    finally:
        cp.close()


def test_prod_refuses_stale_checkpoint_version(scratch, monkeypatch):
    from db.migrate import migrate
    from db.pool import make_pool

    pool = make_pool(scratch["url"])
    try:
        migrate(pool)
    finally:
        pool.close()
    bootstrap(scratch["url"], [], provision=lambda url, **kw: None)
    with psycopg.connect(scratch["url"], autocommit=True) as conn:
        conn.execute("DELETE FROM checkpoint_migrations WHERE v = (SELECT max(v) FROM checkpoint_migrations)")
    monkeypatch.setenv("APP_ENV", "prod")
    cp = checkpoint_pool(scratch["url"])
    try:
        with pytest.raises(RuntimeError, match="bootstrap"):
            make_checkpointer(cp)
    finally:
        cp.close()
