from __future__ import annotations

import asyncio
import socket
import threading
import time

import pytest
from mcp.client import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client

from agents.run_token import mint
from mcp_servers import docs, ledger
from mcp_servers.common import build_server, make_uvicorn_server

SECRET = b"http-test-secret"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def served(world):
    port = _free_port()
    server = build_server("ledger", ledger.TOOLS, pool=world.pool, secret=SECRET)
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
    tok = mint(f.finding_id, "run-1", secret=SECRET)
    ok = asyncio.run(go({"Authorization": f"Bearer {tok}"}))
    assert not isinstance(ok, Exception), ok
    assert not ok.is_error
    assert ok.structured_content["source_id"] == f"payment:{pid}"
    # token for a case that does not exist: error result, no records
    ghost = mint("0" * 64, "run-1", secret=SECRET)
    res = asyncio.run(go({"Authorization": f"Bearer {ghost}"}))
    assert not isinstance(res, Exception)
    assert res.structured_content["error"] == "not_found"
    assert "payment_id" not in res.structured_content


def test_tool_schemas_have_no_token_argument(world):
    for name, tools in (("ledger", ledger.TOOLS), ("docs", docs.TOOLS)):
        server = build_server(name, tools, pool=world.pool, secret=SECRET)

        async def listing(server=server):
            async with Client(server) as c:
                return await c.list_tools()

        listed = asyncio.run(listing())
        assert {t.name for t in listed.tools} == set(tools)
        for t in listed.tools:
            props = set(t.input_schema.get("properties", {}))
            assert props and not any("token" in p or p == "ctx" for p in props), t.name
