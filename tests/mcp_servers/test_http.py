from __future__ import annotations

import asyncio
import socket
import threading
import time
import uuid

import pytest
from mcp.client import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client

from agents.run_token import LocalEcSigner, mint
from mcp_servers import docs, ledger
from mcp_servers.common import build_server, make_uvicorn_server


def _signer(kid: str = "http-test") -> tuple[LocalEcSigner, dict]:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption())
    return LocalEcSigner(pem, kid), {kid: key.public_key()}


SIGNER, KEYS = _signer()
LEDGER_TOOLS = tuple(ledger.TOOLS)


def new_run(pool, case_id: str) -> str:
    run_id = str(uuid.uuid4())
    with pool.connection() as conn:
        conn.execute(
            "INSERT INTO agent_runs (run_id, case_id, requested_by) VALUES (%s, %s, 'u-aud')",
            (run_id, case_id),
        )
    return run_id


def finish_run(pool, run_id: str) -> None:
    with pool.connection() as conn:
        conn.execute("UPDATE agent_runs SET finished_at = now() WHERE run_id = %s", (run_id,))


def token(case_id: str, run_id: str, tools=LEDGER_TOOLS, role: str = "triage") -> str:
    return mint(case_id, run_id, role, tools, signer=SIGNER)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def served(world):
    port = _free_port()
    server = build_server("ledger", ledger.TOOLS, pool=world.pool, public_keys=KEYS)
    uv = make_uvicorn_server(server, port)
    t = threading.Thread(target=uv.run, name="mcp-test-server")
    t.start()
    deadline = time.time() + 10
    while not uv.started and time.time() < deadline:
        time.sleep(0.02)
    assert uv.started
    try:
        yield f"http://127.0.0.1:{port}/mcp", world
    finally:
        uv.should_exit = True
        t.join(10)
        assert not t.is_alive()


async def _call(url, headers, tool, args):
    http = create_mcp_http_client(headers=headers)
    async with http, Client(streamable_http_client(url, http_client=http)) as client:
        return await client.call_tool(tool, args)


def _text(res) -> str:
    return "".join(getattr(c, "text", "") for c in res.content)


def test_http_server_requires_run_token(served):
    url, world = served
    f = world.dup_case()
    s = world.scope(f)
    pid = min(s.payment_ids)

    async def go(headers):
        try:
            return await _call(url, headers, "get_payment", {"payment_id": pid})
        except Exception as exc:  # noqa: BLE001 - a protocol-level refusal also counts as an error
            return exc

    no_token = asyncio.run(go({}))
    assert isinstance(no_token, Exception) or no_token.is_error
    bad = asyncio.run(go({"Authorization": "Bearer nope"}))
    assert isinstance(bad, Exception) or bad.is_error
    run_id = new_run(world.pool, f.finding_id)
    ok = asyncio.run(go({"Authorization": f"Bearer {token(f.finding_id, run_id)}"}))
    assert not isinstance(ok, Exception), ok
    assert not ok.is_error
    assert ok.structured_content["source_id"] == f"payment:{pid}"
    # token for a case that does not exist: error result, no records
    ghost = token("0" * 64, run_id)
    res = asyncio.run(go({"Authorization": f"Bearer {ghost}"}))
    assert not isinstance(res, Exception)
    assert res.structured_content["error"] == "not_found"
    assert "payment_id" not in res.structured_content


def test_tool_schemas_have_no_token_argument(world):
    for name, tools in (("ledger", ledger.TOOLS), ("docs", docs.TOOLS)):
        server = build_server(name, tools, pool=world.pool, public_keys=KEYS)

        async def listing(server=server):
            async with Client(server) as c:
                return await c.list_tools()

        listed = asyncio.run(listing())
        assert {t.name for t in listed.tools} == set(tools)
        for t in listed.tools:
            props = set(t.input_schema.get("properties", {}))
            assert props and not any("token" in p or p == "ctx" for p in props), t.name


def _go(url, tok, tool, args):
    async def go():
        return await _call(url, {"Authorization": f"Bearer {tok}"}, tool, args)

    return asyncio.run(go())


def test_tool_outside_the_token_is_refused(served):
    url, world = served
    f = world.dup_case()
    pid = min(world.scope(f).payment_ids)
    run_id = new_run(world.pool, f.finding_id)
    # a vendor-role token lists no ledger tool but vendor_payments
    tok = token(f.finding_id, run_id, ("vendor_record", "vendor_payments"), role="vendor")
    res = _go(url, tok, "get_payment", {"payment_id": pid})
    assert res.is_error and "unauthorized: tool not allowed" in _text(res)
    assert pid not in _text(res)
    vid = min(world.scope(f).vendor_ids)
    ok = _go(url, tok, "vendor_payments", {"vendor_id": vid, "start": None, "end": None})
    assert not ok.is_error


def test_finished_or_unknown_run_is_refused(served):
    url, world = served
    f = world.dup_case()
    pid = min(world.scope(f).payment_ids)
    run_id = new_run(world.pool, f.finding_id)
    tok = token(f.finding_id, run_id)
    assert not _go(url, tok, "get_payment", {"payment_id": pid}).is_error
    finish_run(world.pool, run_id)
    res = _go(url, tok, "get_payment", {"payment_id": pid})
    assert res.is_error and "unauthorized: run finished" in _text(res)
    for ghost_run in (str(uuid.uuid4()), "run-1"):
        res = _go(url, token(f.finding_id, ghost_run), "get_payment", {"payment_id": pid})
        assert res.is_error and "unauthorized: unknown run" in _text(res)


def test_token_from_untrusted_key_is_refused(served):
    url, world = served
    f = world.dup_case()
    run_id = new_run(world.pool, f.finding_id)
    rogue, _ = _signer("http-test")  # same kid, key the server does not hold
    tok = mint(f.finding_id, run_id, "triage", LEDGER_TOOLS, signer=rogue)
    res = _go(url, tok, "get_payment", {"payment_id": min(world.scope(f).payment_ids)})
    assert res.is_error and "unauthorized: bad signature" in _text(res)


def test_run_check_needs_only_mcp_reader_grants(world, database_url):
    """The finished-run check reads agent_runs (run_id, finished_at) under the read-only role."""
    import secrets

    import psycopg
    from mcp.server.mcpserver.exceptions import ToolError
    from psycopg import sql
    from psycopg.conninfo import make_conninfo

    from db.pool import make_pool
    from mcp_servers.common import check_run, mcp_dsn
    from scripts.provision_db_roles import provision

    login, password = f"mcp_reader_t_{secrets.token_hex(4)}", secrets.token_urlsafe(24)
    provision(database_url, login=login, member_of="mcp_reader", password=password)
    dsn = mcp_dsn({"MCP_DATABASE_URL": make_conninfo(database_url, user=login,
                                                     password=password)})
    pool = make_pool(dsn, max_size=2)
    try:
        f = world.dup_case()
        run_id = new_run(world.pool, f.finding_id)
        check_run(pool, run_id)
        finish_run(world.pool, run_id)
        with pytest.raises(ToolError, match="unauthorized: run finished"):
            check_run(pool, run_id)
        with pytest.raises(ToolError, match="unauthorized: unknown run"):
            check_run(pool, str(uuid.uuid4()))
    finally:
        pool.close()
        with psycopg.connect(database_url, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(login)))
            conn.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(login)))


def test_server_refuses_to_start_without_public_keys(world):
    with pytest.raises(ValueError):
        build_server("ledger", ledger.TOOLS, pool=world.pool, public_keys={})


def test_tool_server_refuses_a_private_key(monkeypatch):
    from mcp_servers.common import run_main

    monkeypatch.setenv("APP_ENV", "dev")
    monkeypatch.setenv("MCP_RUN_TOKEN_SIGNING_KEY", "-----BEGIN PRIVATE KEY-----")
    monkeypatch.setattr("sys.argv", ["ledger"])
    with pytest.raises(SystemExit, match="private"):
        run_main("ledger", ledger.TOOLS, 0)


def test_tool_server_refuses_a_key_vault_signing_key(monkeypatch):
    from mcp_servers.common import run_main

    monkeypatch.setenv("APP_ENV", "dev")
    monkeypatch.delenv("MCP_RUN_TOKEN_SIGNING_KEY", raising=False)
    monkeypatch.setenv("MCP_RUN_TOKEN_KEY_VAULT_KEY_ID", "https://vault.example/keys/k/1")
    monkeypatch.setattr("sys.argv", ["ledger"])
    with pytest.raises(SystemExit, match="sign"):
        run_main("ledger", ledger.TOOLS, 0)


def test_pilot_tool_server_refuses_a_superuser_role(monkeypatch, database_url):
    from mcp_servers.common import run_main

    monkeypatch.delenv("MCP_RUN_TOKEN_SIGNING_KEY", raising=False)
    monkeypatch.delenv("MCP_RUN_TOKEN_KEY_VAULT_KEY_ID", raising=False)
    monkeypatch.setattr("mcp_servers.common.public_keys_from_env", lambda: {"k": object()})
    monkeypatch.setenv("APP_ENV", "pilot")
    monkeypatch.setenv("MCP_DATABASE_URL", database_url)  # the test login: superuser
    monkeypatch.setattr("sys.argv", ["ledger"])
    with pytest.raises(RuntimeError, match="superuser"):
        run_main("ledger", ledger.TOOLS, 0)


@pytest.mark.parametrize("value", [None, "Pilot", " pilot", "production", ""])
def test_tool_server_refuses_unknown_app_env(monkeypatch, value):
    from mcp_servers.common import run_main

    if value is None:
        monkeypatch.delenv("APP_ENV", raising=False)
    else:
        monkeypatch.setenv("APP_ENV", value)
    monkeypatch.setattr("sys.argv", ["ledger"])
    with pytest.raises(SystemExit, match="APP_ENV"):
        run_main("ledger", ledger.TOOLS, 0)


def test_dev_tool_server_skips_the_role_check(monkeypatch, database_url):
    from mcp_servers import common

    monkeypatch.delenv("MCP_RUN_TOKEN_SIGNING_KEY", raising=False)
    monkeypatch.delenv("MCP_RUN_TOKEN_KEY_VAULT_KEY_ID", raising=False)
    monkeypatch.setattr(common, "public_keys_from_env", lambda: {"k": object()})
    monkeypatch.setenv("APP_ENV", "dev")
    monkeypatch.setenv("MCP_DATABASE_URL", database_url)
    monkeypatch.setattr("sys.argv", ["ledger"])
    monkeypatch.setattr("db.roles.assert_runtime_role",
                        lambda *a: pytest.fail("role check must not run in dev"))
    started = []
    monkeypatch.setattr(common, "build_server", lambda *a, **k: object())
    monkeypatch.setattr(common, "make_uvicorn_server",
                        lambda server, port: type("S", (), {"run": lambda self: started.append(1)})())
    common.run_main("ledger", ledger.TOOLS, 0)
    assert started == [1]
