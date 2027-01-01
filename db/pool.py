"""Postgres connections: pools and one-off connections, with optional Entra token auth.

With ``DATABASE_ENTRA_AUTH=1`` (hosted pilot) each new connection uses a fresh managed-identity
access token as its password; no password is ever in a URL or environment variable.
"""

from __future__ import annotations

import os
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

ENTRA_AUTH_ENV = "DATABASE_ENTRA_AUTH"
POSTGRES_TOKEN_SCOPE = "https://ossrdbms-aad.database.windows.net/.default"

_CREDENTIAL: Any = None


def _entra_enabled() -> bool:
    return os.environ.get(ENTRA_AUTH_ENV) == "1"


def _credential() -> Any:
    """The process-wide managed-identity credential, built on first use."""
    global _CREDENTIAL
    if _CREDENTIAL is None:
        from azure.identity import ManagedIdentityCredential

        _CREDENTIAL = ManagedIdentityCredential(client_id=os.environ["AZURE_CLIENT_ID"])
    return _CREDENTIAL


def connect_kwargs(credential: Any = None) -> dict[str, Any]:
    """Extra ``connect`` arguments: empty unless Entra auth is on, else a fresh token password.

    The credential caches its token until near expiry, so calling this per connection is cheap."""
    if not _entra_enabled():
        return {}
    cred = credential if credential is not None else _credential()
    return {"password": cred.get_token(POSTGRES_TOKEN_SCOPE).token, "sslmode": "require"}


def connect(url: str, **kw: Any) -> psycopg.Connection:
    """``psycopg.connect`` with Entra token auth when enabled."""
    return psycopg.connect(url, **{**connect_kwargs(), **kw})


def pool_kwargs(**fixed: Any):
    """A callable for ``ConnectionPool(kwargs=...)``: ``fixed`` plus fresh auth per connection."""

    def kwargs() -> dict[str, Any]:
        return {**fixed, **connect_kwargs()}

    return kwargs


def make_pool(url: str, *, min_size: int = 1, max_size: int = 10) -> ConnectionPool:
    """Open a pool; each connection has autocommit off and dict_row rows."""
    pool = ConnectionPool(
        url,
        min_size=min_size,
        max_size=max_size,
        kwargs=pool_kwargs(autocommit=False, row_factory=dict_row),
        open=False,
    )
    pool.open(wait=True)
    return pool
