"""Hosted settings of the tool-server wrapper: bind host and the open health route."""

from __future__ import annotations

from starlette.testclient import TestClient

from mcp_servers import ledger
from mcp_servers.common import build_server, make_uvicorn_server


def _server():
    return build_server("ledger", ledger.TOOLS, pool=None, public_keys={"k": object()})


def test_bind_host_default_is_loopback(monkeypatch):
    monkeypatch.delenv("MCP_BIND_HOST", raising=False)
    assert make_uvicorn_server(_server(), 9).config.host == "127.0.0.1"


def test_bind_host_from_env(monkeypatch):
    monkeypatch.setenv("MCP_BIND_HOST", "0.0.0.0")
    assert make_uvicorn_server(_server(), 9).config.host == "0.0.0.0"


def test_mcp_healthz(monkeypatch):
    monkeypatch.delenv("MCP_BIND_HOST", raising=False)
    app = _server().streamable_http_app(host="127.0.0.1")
    with TestClient(app, base_url="http://127.0.0.1") as c:
        r = c.get("/healthz")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}
