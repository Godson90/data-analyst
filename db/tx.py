"""Request-scoped connection binding so stores can join a caller's transaction."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

import psycopg

current_connection: ContextVar[psycopg.Connection | None] = ContextVar(
    "current_connection", default=None
)


@contextmanager
def bound(conn: psycopg.Connection) -> Iterator[psycopg.Connection]:
    """Make `conn` the current connection for the duration of the block."""
    token = current_connection.set(conn)
    try:
        yield conn
    finally:
        current_connection.reset(token)
