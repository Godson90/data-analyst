from __future__ import annotations

from db.tx import bound, current_connection


def test_bound_sets_and_resets():
    sentinel = object()
    assert current_connection.get() is None
    with bound(sentinel) as conn:
        assert conn is sentinel
        assert current_connection.get() is sentinel
    assert current_connection.get() is None
