"""Entra-authenticated Postgres connections: a fresh token per new connection, no Azure calls."""

from __future__ import annotations

import re
from pathlib import Path

from psycopg.rows import dict_row

import db.pool as pool_mod
from db.pool import POSTGRES_TOKEN_SCOPE, connect_kwargs, make_pool

ROOT = Path(__file__).resolve().parents[2]


class _Token:
    def __init__(self, token: str) -> None:
        self.token = token


class FakeCredential:
    def __init__(self, tokens: list[str]) -> None:
        self._tokens = list(tokens)
        self.scopes: list[str] = []

    def get_token(self, scope: str) -> _Token:
        self.scopes.append(scope)
        return _Token(self._tokens.pop(0))


def test_off_by_default(monkeypatch):
    monkeypatch.delenv("DATABASE_ENTRA_AUTH", raising=False)
    assert connect_kwargs() == {}


def test_fresh_token_per_connection(monkeypatch):
    monkeypatch.setenv("DATABASE_ENTRA_AUTH", "1")
    cred = FakeCredential(tokens=["t1", "t2"])
    assert connect_kwargs(cred) == {"password": "t1", "sslmode": "require"}
    assert connect_kwargs(cred)["password"] == "t2"
    assert cred.scopes == [POSTGRES_TOKEN_SCOPE, POSTGRES_TOKEN_SCOPE]


def test_pool_kwargs_is_callable_and_keeps_row_factory(monkeypatch):
    monkeypatch.setenv("DATABASE_ENTRA_AUTH", "1")
    cred = FakeCredential(tokens=["a", "b"])
    monkeypatch.setattr(pool_mod, "_credential", lambda: cred)
    seen = {}

    class FakePool:
        def __init__(self, url, **kw):
            seen.update(kw)

        def open(self, **kw):
            pass

    monkeypatch.setattr(pool_mod, "ConnectionPool", FakePool)
    make_pool("postgresql://u@h/d")
    kwargs = seen["kwargs"]
    assert callable(kwargs)
    first = kwargs()
    assert first["row_factory"] is dict_row
    assert first["autocommit"] is False
    assert first["password"] == "a"
    assert kwargs()["password"] == "b"


def test_pool_kwargs_have_no_password_when_off(monkeypatch):
    monkeypatch.delenv("DATABASE_ENTRA_AUTH", raising=False)
    kwargs = pool_mod.pool_kwargs(autocommit=True, row_factory=dict_row)
    assert kwargs() == {"autocommit": True, "row_factory": dict_row}


def test_credential_is_built_once_and_only_when_enabled(monkeypatch):
    built = []

    class FakeManaged:
        def __init__(self, client_id):
            built.append(client_id)

    import azure.identity

    monkeypatch.setattr(azure.identity, "ManagedIdentityCredential", FakeManaged)
    monkeypatch.setattr(pool_mod, "_CREDENTIAL", None)
    monkeypatch.setenv("AZURE_CLIENT_ID", "cid")
    monkeypatch.delenv("DATABASE_ENTRA_AUTH", raising=False)
    connect_kwargs()
    assert built == []
    monkeypatch.setenv("DATABASE_ENTRA_AUTH", "1")
    c1 = pool_mod._credential()
    c2 = pool_mod._credential()
    assert c1 is c2 and built == ["cid"]


def test_no_direct_psycopg_connect_left():
    offenders = []
    for folder in ("db", "scripts", "agents", "api", "mcp_servers"):
        for path in (ROOT / folder).rglob("*.py"):
            if path == ROOT / "db" / "pool.py":
                continue
            if re.search(r"\bpsycopg\.connect\(", path.read_text(encoding="utf-8")):
                offenders.append(str(path.relative_to(ROOT)))
    assert offenders == []
    assert not re.search(
        r"\bConnectionPool\(", (ROOT / "agents" / "pipeline.py").read_text(encoding="utf-8")
    ) or "pool_kwargs" in (ROOT / "agents" / "pipeline.py").read_text(encoding="utf-8")
