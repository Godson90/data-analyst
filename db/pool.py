"""Connection pool factory: non-autocommit connections returning dict rows."""

from __future__ import annotations

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool


def make_pool(url: str, *, min_size: int = 1, max_size: int = 10) -> ConnectionPool:
    """Open a pool; each connection has autocommit off and dict_row rows."""
    pool = ConnectionPool(
        url,
        min_size=min_size,
        max_size=max_size,
        kwargs={"autocommit": False, "row_factory": dict_row},
        open=False,
    )
    pool.open(wait=True)
    return pool
