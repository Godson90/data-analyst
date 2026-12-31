"""``GET /healthz``: liveness for the hosted platform. Open, no data, never audited."""

from __future__ import annotations


def _audit_count(pool) -> int:
    with pool.connection() as conn:
        return conn.execute("SELECT count(*) AS n FROM audit_log").fetchone()["n"]


def test_api_healthz_open_and_unaudited(client, audit, clean_db):
    before = _audit_count(clean_db)
    r = client.get("/healthz")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}
    assert _audit_count(clean_db) == before


def test_healthz_not_under_docs(client):
    assert client.get("/docs/healthz").status_code == 404
