"""MCP wrapper shared by the case-scoped, read-only servers.

Each tool is a pure function ``(pool, scope, **args) -> dict``. The wrapper verifies the run
token from the ``Authorization: Bearer`` header of the incoming HTTP request (never a tool
argument, so it never reaches the model), loads the case scope and calls the function.
"""

from __future__ import annotations

import argparse
import inspect
import os
from collections.abc import Callable, Mapping
from typing import Any

import anyio
import uvicorn
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from agents.run_token import InvalidRunToken, RunScope, secret_from_env, verify
from mcp_servers.scope import UnknownCase, load_scope

HOST = "127.0.0.1"


def bearer_token(headers: Mapping[str, str] | None) -> str | None:
    for key, value in (headers or {}).items():
        if key.lower() == "authorization":
            scheme, _, token = value.partition(" ")
            if scheme.lower() == "bearer" and token.strip():
                return token.strip()
    return None


def _run_scope(ctx: Context, secret: bytes) -> RunScope:
    token = bearer_token(ctx.headers)
    if token is None:
        raise ToolError("unauthorized: missing run token")
    try:
        return verify(token, secret=secret)
    except InvalidRunToken as exc:
        raise ToolError(f"unauthorized: {exc}") from exc


def _wrap(tool_name: str, fn: Callable[..., dict], pool, secret: bytes) -> Callable:
    params = list(inspect.signature(fn).parameters.values())[2:]  # after (pool, scope)
    hints = inspect.get_annotations(fn, eval_str=True)

    async def wrapper(*, ctx: Context, **kwargs: Any) -> dict[str, Any]:
        run = _run_scope(ctx, secret)

        def call() -> dict:
            try:
                scope = load_scope(pool, run.case_id)
            except UnknownCase:
                return {"error": "not_found", "detail": "Unknown case"}
            return fn(pool, scope, **kwargs)

        return await anyio.to_thread.run_sync(call)

    wrapper.__name__ = tool_name
    wrapper.__doc__ = fn.__doc__
    wrapper.__signature__ = inspect.Signature(  # type: ignore[attr-defined]
        [
            *[p.replace(kind=inspect.Parameter.KEYWORD_ONLY) for p in params],
            inspect.Parameter("ctx", inspect.Parameter.KEYWORD_ONLY, annotation=Context),
        ],
        return_annotation=dict[str, Any],
    )
    wrapper.__annotations__ = {
        **{p.name: hints.get(p.name, p.annotation) for p in params},
        "ctx": Context,
        "return": dict[str, Any],
    }
    return wrapper


def build_server(
    name: str, tools: Mapping[str, Callable[..., dict]], *, pool, secret: bytes
) -> MCPServer:
    """Wrap pure tool functions as MCP tools. Their arguments are exactly the function's
    keyword arguments after ``(pool, scope)``; there is no token argument."""
    if not secret:
        raise ValueError("a run token secret is required")
    server = MCPServer(name)
    for tool_name, fn in tools.items():
        desc = (fn.__doc__ or "").strip() or None
        server.tool(name=tool_name, description=desc)(_wrap(tool_name, fn, pool, secret))
    return server


def make_uvicorn_server(server: MCPServer, port: int) -> uvicorn.Server:
    app = server.streamable_http_app(host=HOST)
    return uvicorn.Server(uvicorn.Config(app, host=HOST, port=port, log_level="warning"))


def mcp_dsn(env: Mapping[str, str]) -> str:
    """The MCP servers' DSN: ``MCP_DATABASE_URL`` (the mcp_reader login), forced read-only."""
    from psycopg.conninfo import make_conninfo

    url = env.get("MCP_DATABASE_URL")
    if not url:
        raise SystemExit("MCP_DATABASE_URL is not set (log in as the mcp_reader role)")
    # Belt and braces: the role is read-only, and so is every session it opens.
    return make_conninfo(url, options="-c default_transaction_read_only=on")


def run_main(name: str, tools: Mapping[str, Callable[..., dict]], default_port: int) -> None:
    parser = argparse.ArgumentParser(description=f"{name} MCP server (read-only, case-scoped)")
    parser.add_argument("--port", type=int, default=default_port)
    args = parser.parse_args()
    secret = secret_from_env()  # refuses to start without MCP_RUN_TOKEN_SECRET
    url = mcp_dsn(os.environ)
    from db.pool import make_pool

    pool = make_pool(url, min_size=1, max_size=4)
    try:
        make_uvicorn_server(build_server(name, tools, pool=pool, secret=secret), args.port).run()
    finally:
        pool.close()
