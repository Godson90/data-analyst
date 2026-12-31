import json

import pytest

from scripts import bootstrap_db
from scripts.bootstrap_db import bootstrap


def _principals():
    return [
        {"login": "id-api", "object_id": "11111111-1111-1111-1111-111111111111",
         "member_of": "app_runtime"},
        {"login": "id-ledger", "object_id": "22222222-2222-2222-2222-222222222222",
         "member_of": "mcp_reader"},
    ]


def test_bootstrap_migrates_then_provisions_each(database_url, pg_pool, capsys):
    calls = []
    lines = bootstrap(database_url, _principals(), provision=lambda url, **kw: calls.append(kw))
    assert [(c["login"], c["member_of"]) for c in calls] == [
        ("id-api", "app_runtime"), ("id-ledger", "mcp_reader")]
    assert calls[0]["entra_principal"] == "11111111-1111-1111-1111-111111111111"
    assert len(lines) == 2 and "id-api" in lines[0]
    with pg_pool.connection() as conn:
        n = conn.execute("SELECT count(*) AS n FROM schema_migrations").fetchone()["n"]
    assert n > 0
    # idempotent
    bootstrap(database_url, _principals(), provision=lambda url, **kw: None)


def test_bootstrap_refuses_unknown_group(database_url):
    bad = [{"login": "x", "object_id": "g", "member_of": "admin"}]
    calls = []
    with pytest.raises(SystemExit, match="member_of"):
        bootstrap(database_url, bad, provision=lambda url, **kw: calls.append(kw))
    assert calls == []


def test_bootstrap_main_refuses_bad_env(monkeypatch, database_url):
    for env in (None, "dev", "staging"):
        if env is None:
            monkeypatch.delenv("APP_ENV", raising=False)
        else:
            monkeypatch.setenv("APP_ENV", env)
        with pytest.raises(SystemExit, match="APP_ENV"):
            bootstrap_db.main(["--url", database_url, "--principals", json.dumps(_principals())])
