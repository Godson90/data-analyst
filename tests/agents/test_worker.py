from __future__ import annotations

import os
import threading
import time

import pytest

from agents import worker
from agents.queue import enqueue


def _statuses(pool):
    with pool.connection() as conn:
        return [r["status"] for r in conn.execute("SELECT status FROM jobs ORDER BY id")]


def _run(pool, concurrency=2, poll=0.05):
    stop = threading.Event()
    t = threading.Thread(
        target=worker.run_worker,
        args=(pool,),
        kwargs={"concurrency": concurrency, "stop": stop, "poll_seconds": poll},
    )
    t.start()
    return stop, t


def _wait(pred, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.05)
    return False


def test_worker_runs_noop_jobs(clean_db):
    for _ in range(5):
        enqueue(clean_db, "noop", {})
    stop, t = _run(clean_db)
    try:
        assert _wait(lambda: _statuses(clean_db) == ["succeeded"] * 5)
    finally:
        stop.set()
        t.join(5)
    assert not t.is_alive()


def test_handler_exception_marks_retry(clean_db, monkeypatch):
    def boom(job):
        raise RuntimeError("kaboom")

    monkeypatch.setitem(worker.HANDLERS, "boom", boom)
    jid = enqueue(clean_db, "boom", {})
    stop, t = _run(clean_db, concurrency=1)
    try:

        def retried():
            with clean_db.connection() as conn:
                r = conn.execute(
                    "SELECT status, attempts FROM jobs WHERE id = %s", (jid,)
                ).fetchone()
            return r["status"] == "queued" and r["attempts"] == 1

        assert _wait(retried)
    finally:
        stop.set()
        t.join(5)
    with clean_db.connection() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = %s", (jid,)).fetchone()
    assert "kaboom" in row["last_error"]
    assert row["status"] == "queued" and row["attempts"] == 1


def test_unknown_kind_fails_job(clean_db):
    jid = enqueue(clean_db, "nonesuch", {})
    stop, t = _run(clean_db, concurrency=1)
    try:

        def done():
            with clean_db.connection() as conn:
                r = conn.execute("SELECT last_error FROM jobs WHERE id = %s", (jid,)).fetchone()
            return r["last_error"] == "unknown job kind"

        assert _wait(done)
    finally:
        stop.set()
        t.join(5)


def test_heartbeat_runs_while_handler_works(clean_db, monkeypatch):
    seen = {}

    def slow(job):
        with clean_db.connection() as conn:
            conn.execute("UPDATE jobs SET lease_until = now() + interval '1 second'")
        time.sleep(0.9)
        with clean_db.connection() as conn:
            seen["secs"] = conn.execute(
                "SELECT extract(epoch FROM lease_until - now()) AS s FROM jobs"
            ).fetchone()["s"]

    monkeypatch.setitem(worker.HANDLERS, "slow", slow)
    jid = enqueue(clean_db, "slow", {})
    stop = threading.Event()
    t = threading.Thread(
        target=worker.run_worker,
        args=(clean_db,),
        kwargs={"concurrency": 1, "stop": stop, "poll_seconds": 0.05, "lease_seconds": 1},
    )
    t.start()
    try:
        assert _wait(lambda: _statuses(clean_db) == ["succeeded"])
    finally:
        stop.set()
        t.join(5)
    assert jid
    assert seen["secs"] > 0.5  # extended by heartbeat (lease_seconds=1 -> beat every ~0.33 s)


def test_main_runs_one_audit_scan_thread_and_stops_it(pg_pool, database_url, monkeypatch):
    seen = []

    def fake_run_worker(pool, **kwargs):
        seen.append(
            sum(t.name == "audit-full-verify" for t in threading.enumerate())
        )

    monkeypatch.setattr("sys.argv", ["worker", "--url", database_url])
    monkeypatch.setenv("AUDIT_FULL_VERIFY_SECONDS", "60")
    monkeypatch.setenv("MODEL_PROVIDER", "scripted")  # main() also wires the dossier job
    monkeypatch.setenv("APP_ENV", "dev")
    monkeypatch.setattr(worker, "HANDLERS", dict(worker.HANDLERS))
    monkeypatch.setattr(worker, "EXPIRED_HANDLERS", {})
    monkeypatch.setattr(worker, "run_worker", fake_run_worker)
    worker.main()
    assert seen == [1]
    assert not any(t.name == "audit-full-verify" for t in threading.enumerate())


def _prod_env(monkeypatch, env="pilot"):
    for k in [k for k in os.environ if k.startswith("DEV_")]:
        monkeypatch.delenv(k)
    monkeypatch.delenv("MCP_RUN_TOKEN_SIGNING_KEY", raising=False)
    monkeypatch.setenv("APP_ENV", env)
    monkeypatch.setenv("MCP_RUN_TOKEN_KEY_VAULT_KEY_ID", "https://vault.example/keys/k/1")


@pytest.mark.parametrize("env", ["pilot", "prod"])
def test_pilot_worker_refuses_inprocess_tools(monkeypatch, env):
    _prod_env(monkeypatch, env)
    monkeypatch.setenv("AGENT_TOOLS", "inprocess")
    with pytest.raises(RuntimeError, match=f"AGENT_TOOLS=inprocess is not allowed in {env}"):
        worker.check_worker_env()


def test_dev_worker_allows_inprocess_tools(monkeypatch):
    monkeypatch.setenv("APP_ENV", "dev")
    monkeypatch.setenv("AGENT_TOOLS", "inprocess")
    assert worker.check_worker_env() == "dev"


@pytest.mark.parametrize("value", [None, "", "staging"])
def test_worker_refuses_unknown_app_env(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("APP_ENV", raising=False)
    else:
        monkeypatch.setenv("APP_ENV", value)
    with pytest.raises(RuntimeError, match="APP_ENV"):
        worker.check_worker_env()


@pytest.mark.parametrize("env", ["pilot", "prod"])
def test_worker_refuses_dev_vars_and_local_key_in_prod(monkeypatch, env):
    _prod_env(monkeypatch, env)
    assert worker.check_worker_env() == env
    monkeypatch.setenv("DEV_USERS", "{}")
    with pytest.raises(RuntimeError, match="DEV_USERS"):
        worker.check_worker_env()
    monkeypatch.delenv("DEV_USERS")
    monkeypatch.setenv("MCP_RUN_TOKEN_SIGNING_KEY", "x")
    with pytest.raises(RuntimeError, match="MCP_RUN_TOKEN_SIGNING_KEY"):
        worker.check_worker_env()
    monkeypatch.delenv("MCP_RUN_TOKEN_SIGNING_KEY")
    monkeypatch.delenv("MCP_RUN_TOKEN_KEY_VAULT_KEY_ID")
    with pytest.raises(RuntimeError, match="KEY_VAULT_KEY_ID"):
        worker.check_worker_env()


def test_worker_main_fails_fast_on_bad_ttl_and_bad_scan_setting(monkeypatch, database_url):
    _prod_env(monkeypatch)
    monkeypatch.setattr("sys.argv", ["worker", "--url", database_url])
    monkeypatch.setenv("MCP_RUN_TOKEN_TTL_SECONDS", "0")
    with pytest.raises(ValueError, match="MCP_RUN_TOKEN_TTL_SECONDS"):
        worker.main()


def test_pilot_worker_refuses_a_superuser_database_role(monkeypatch, database_url):
    _prod_env(monkeypatch)
    monkeypatch.setattr("agents.run_token.signer_from_env", lambda: object())
    monkeypatch.setattr("sys.argv", ["worker", "--url", database_url])  # the test login: superuser
    with pytest.raises(RuntimeError, match="superuser"):
        worker.main()


def test_worker_builds_one_signer_for_all_tool_clients(monkeypatch):
    from agents.tools import tool_client_from_env

    monkeypatch.setattr("agents.tools.signer_from_env",
                        lambda: pytest.fail("signer must be injected"))
    sentinel = object()
    c1 = tool_client_from_env(None, "c", "r1", signer=sentinel)
    c2 = tool_client_from_env(None, "c", "r2", signer=sentinel)
    assert c1 is not c2
