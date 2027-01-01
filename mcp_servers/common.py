"""MCP wrapper shared by the case-scoped, read-only servers.

Each tool is a pure function ``(pool, scope, **args) -> dict``. The wrapper verifies the ES256
run token from the ``Authorization: Bearer`` header of the incoming HTTP request (never a tool
argument, so it never reaches the model) with public keys only, refuses a tool the token does not
list and a run that has finished, loads the case scope and calls the function. A refusal is a tool
error, which the agent loop records like any other tool result.
"""

from __future__ import annotations

import argparse
import inspect
import os
import uuid
from collections.abc import Callable, Mapping
from typing import Any

import anyio
import uvicorn
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from agents.run_token import (
    KEY_VAULT_KEY_ID_ENV,
    SIGNING_KEY_ENV,
    InvalidRunToken,
    RunScope,
    public_keys_from_env,
    verify,
)
from mcp_servers.scope import UnknownCase, load_scope

HOST = "127.0.0.1"


def bearer_token(headers: Mapping[str, str] | None) -> str | None:
    for key, value in (headers or {}).items():
        if key.lower() == "authorization":
            scheme, _, token = value.partition(" ")
            if scheme.lower() == "bearer" and token.strip():
                return token.strip()
    return None


def _run_scope(headers: Mapping[str, str] | None, public_keys: Mapping[str, Any]) -> RunScope:
    """Verify the run token. May block on a Key Vault key refresh, so callers run it in a
    worker thread, never on the event loop."""
    token = bearer_token(headers)
    if token is None:
        raise ToolError("unauthorized: missing run token")
    try:
        return verify(token, public_keys=public_keys)
    except InvalidRunToken as exc:
        raise ToolError(f"unauthorized: {exc}") from exc


def check_run(pool, run_id: str) -> None:
    """Refuse a run that has finished (a token dies with its run) or that does not exist.
    Reads only ``agent_runs (run_id, finished_at)``, which ``mcp_reader`` may select."""
    try:
        rid = uuid.UUID(run_id)
    except (ValueError, AttributeError, TypeError) as exc:
        raise ToolError("unauthorized: unknown run") from exc
    with pool.connection() as conn:
        row = conn.execute(
            "SELECT finished_at FROM agent_runs WHERE run_id = %s", (rid,)
        ).fetchone()
    if row is None:
        raise ToolError("unauthorized: unknown run")
    finished = row["finished_at"] if isinstance(row, Mapping) else row[0]
    if finished is not None:
        raise ToolError("unauthorized: run finished")


def _wrap(
    tool_name: str, fn: Callable[..., dict], pool, public_keys: Mapping[str, Any]
) -> Callable:
    params = list(inspect.signature(fn).parameters.values())[2:]  # after (pool, scope)
    hints = inspect.get_annotations(fn, eval_str=True)

    async def wrapper(*, ctx: Context, **kwargs: Any) -> dict[str, Any]:
        headers = ctx.headers  # read on the loop; verification below runs in the thread

        def call() -> dict:
            run = _run_scope(headers, public_keys)
            if tool_name not in run.tools:
                raise ToolError("unauthorized: tool not allowed")
            check_run(pool, run.run_id)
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
    name: str, tools: Mapping[str, Callable[..., dict]], *, pool, public_keys: Mapping[str, Any]
) -> MCPServer:
    """Wrap pure tool functions as MCP tools. Their arguments are exactly the function's
    keyword arguments after ``(pool, scope)``; there is no token argument. ``public_keys``
    maps each trusted ``kid`` to its P-256 public key."""
    if not public_keys:
        raise ValueError("at least one run-token public key is required")
    keys = public_keys if hasattr(public_keys, "get") else dict(public_keys)
    server = MCPServer(name)

    @server.custom_route("/healthz", methods=["GET"])
    async def healthz(request):  # liveness probe: open, no data
        from starlette.responses import JSONResponse

        return JSONResponse({"status": "ok"})

    for tool_name, fn in tools.items():
        desc = (fn.__doc__ or "").strip() or None
        server.tool(name=tool_name, description=desc)(_wrap(tool_name, fn, pool, keys))
    return server


def make_uvicorn_server(server: MCPServer, port: int) -> uvicorn.Server:
    host = (os.environ.get("MCP_BIND_HOST") or "").strip() or HOST
    app = server.streamable_http_app(host=host)
    return uvicorn.Server(uvicorn.Config(app, host=host, port=port, log_level="warning"))


def mcp_dsn(env: Mapping[str, str]) -> str:
    """The MCP servers' DSN: ``MCP_DATABASE_URL`` (the mcp_reader login), forced read-only."""
    from psycopg.conninfo import make_conninfo

    url = env.get("MCP_DATABASE_URL")
    if not url:
        raise SystemExit("MCP_DATABASE_URL is not set (log in as the mcp_reader role)")
    # Belt and braces: the role is read-only, and so is every session it opens.
    return make_conninfo(url, options="-c default_transaction_read_only=on")


def run_main(name: str, tools: Mapping[str, Callable[..., dict]], default_port: int) -> None:
    app_env = os.environ.get("APP_ENV")
    if app_env not in ("dev", "pilot", "prod"):  # fail closed: a typo must not skip the role check
        raise SystemExit(f"APP_ENV must be dev, pilot or prod, got {app_env!r}")
    parser = argparse.ArgumentParser(description=f"{name} MCP server (read-only, case-scoped)")
    parser.add_argument("--port", type=int, default=default_port)
    args = parser.parse_args()
    if os.environ.get(SIGNING_KEY_ENV):
        raise SystemExit(f"{SIGNING_KEY_ENV} is set: tool servers must not hold a private key")
    if os.environ.get(KEY_VAULT_KEY_ID_ENV):
        raise SystemExit(f"{KEY_VAULT_KEY_ID_ENV} is set: tool servers must not sign run tokens")
    public_keys = public_keys_from_env()  # refuses to start without MCP_RUN_TOKEN_PUBLIC_KEYS
    url = mcp_dsn(os.environ)
    from db.pool import make_pool

    pool = make_pool(url, min_size=1, max_size=4)
    try:
        if app_env != "dev":
            from db.roles import assert_runtime_role

            assert_runtime_role(pool, "mcp_reader")
        server = build_server(name, tools, pool=pool, public_keys=public_keys)
        make_uvicorn_server(server, args.port).run()
    finally:
        pool.close()
