"""Tool clients the agent loop calls: in-process (dev/tests) or MCP over streamable HTTP.

Tool definitions are strict JSON schemas built here. None has a run-token parameter: over
HTTP the token travels in the ``Authorization`` header, so the model never sees it. Each agent
step gets its own client from ``for_role``, whose token lists only that role's tools.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from collections.abc import Callable, Mapping
from typing import Any, Protocol

from agents.run_token import mint, signer_from_env
from api.audit import canonical_json
from mcp_servers import docs, ledger, vendor
from mcp_servers.scope import load_scope

_STR = {"type": "string"}
_OPT_DATE = {"type": ["string", "null"], "description": "ISO date YYYY-MM-DD, or null"}
_DOC_ID = {
    "type": "string",
    "description": "Document id such as D00254, as returned by list_documents. Not a payment id.",
}

# tool -> (server, description, properties)
_SPECS: dict[str, tuple[str, str, dict[str, dict]]] = {
    "get_payment": ("ledger", "Ledger payment record by payment id.", {"payment_id": _STR}),
    "vendor_payments": (
        "ledger",
        "Payments to a vendor in a bounded date window (defaults around the case payments).",
        {"vendor_id": _STR, "start": _OPT_DATE, "end": _OPT_DATE},
    ),
    "payments_by_invoice": (
        "ledger", "Payments to the case's vendors with this invoice number.", {"invoice_no": _STR}
    ),
    "list_documents": ("docs", "Invoice documents on file for a payment.", {"payment_id": _STR}),
    "read_document": (
        "docs", "Extracted text of an invoice document, page by page.", {"doc_id": _DOC_ID}
    ),
    "vendor_record": (
        "vendor", "Vendor master record; sensitive values are masked.", {"vendor_id": _STR}
    ),
    "exclusion_check": (
        "vendor", "Whether the vendor is on an exclusion list.", {"vendor_id": _STR}
    ),
    "employee_match": (
        "vendor",
        "Employees sharing a bank account, address or phone with the vendor (flags only).",
        {"vendor_id": _STR},
    ),
    "compare_remit_to": (
        "vendor",
        "Invoice remit-to details compared with the vendor master (match flags only).",
        {"doc_id": _DOC_ID},
    ),
}

ROLE_TOOLS: dict[str, tuple[str, ...]] = {
    "triage": ("get_payment", "vendor_payments", "payments_by_invoice", "list_documents"),
    "invoice_document": ("list_documents", "read_document", "get_payment"),
    "vendor": (
        "vendor_record", "exclusion_check", "employee_match", "list_documents",
        "compare_remit_to", "vendor_payments",
    ),
    "critic": (),
    "workpaper": (),
}

_FUNCS: dict[str, Callable[..., dict]] = {**ledger.TOOLS, **docs.TOOLS, **vendor.TOOLS}

DEFAULT_URLS = {
    "ledger": f"http://127.0.0.1:{ledger.DEFAULT_PORT}/mcp",
    "vendor": f"http://127.0.0.1:{vendor.DEFAULT_PORT}/mcp",
    "docs": f"http://127.0.0.1:{docs.DEFAULT_PORT}/mcp",
}


def definitions(role: str) -> list[dict]:
    out = []
    for name in ROLE_TOOLS.get(role, ()):
        _, desc, props = _SPECS[name]
        out.append(
            {
                "name": name,
                "description": desc,
                "strict": True,
                "input_schema": {
                    "type": "object",
                    "properties": dict(props),
                    "required": list(props),
                    "additionalProperties": False,
                },
            }
        )
    return out


def _clean_args(args: Any) -> dict | None:
    if not isinstance(args, dict):
        return None
    return {k: v for k, v in args.items() if v is not None}


class ToolClient(Protocol):
    def call(self, tool: str, args: dict) -> dict: ...

    def definitions(self, role: str) -> list[dict]: ...

    def for_role(self, role: str) -> ToolClient: ...


class InProcessToolClient:
    """Calls the case-scoped tool functions directly (dev and tests only)."""

    def __init__(self, pool, scope) -> None:
        self._pool = pool
        self._scope = scope

    def definitions(self, role: str) -> list[dict]:
        return definitions(role)

    def for_role(self, role: str) -> InProcessToolClient:
        return self

    def call(self, tool: str, args: dict) -> dict:
        fn = _FUNCS.get(tool)
        clean = _clean_args(args)
        if fn is None or clean is None:
            return {"error": "invalid_argument", "detail": "unknown tool or bad arguments"}
        try:
            return fn(self._pool, self._scope, **clean)
        except TypeError:
            return {"error": "invalid_argument", "detail": "unexpected arguments"}


class HttpToolClient:
    """Calls the MCP servers over streamable HTTP with the run token as a bearer header.

    ``mint_for_role(role)`` returns a token for this run whose tools are ``ROLE_TOOLS[role]``.
    The client built by the caller holds no token; ``for_role`` returns one that does."""

    def __init__(
        self, urls: Mapping[str, str], mint_for_role: Callable[[str], str],
        *, _token: str | None = None,
    ) -> None:
        self._urls = dict(urls)
        self._mint_for_role = mint_for_role
        self._token = _token

    def definitions(self, role: str) -> list[dict]:
        return definitions(role)

    def for_role(self, role: str) -> HttpToolClient:
        if role not in ROLE_TOOLS:
            raise ValueError(f"unknown agent role {role!r}")
        return HttpToolClient(self._urls, self._mint_for_role, _token=self._mint_for_role(role))

    async def _call(self, url: str, tool: str, args: dict):
        from mcp.client import Client
        from mcp.client.streamable_http import streamable_http_client
        from mcp.shared._httpx_utils import create_mcp_http_client

        http = create_mcp_http_client(headers={"Authorization": f"Bearer {self._token}"})
        async with http, Client(streamable_http_client(url, http_client=http)) as client:
            return await client.call_tool(tool, args)

    def call(self, tool: str, args: dict) -> dict:
        if self._token is None:
            raise RuntimeError("call for_role(role) first: a run token is minted per role")
        spec = _SPECS.get(tool)
        clean = _clean_args(args)
        if spec is None or clean is None:
            return {"error": "invalid_argument", "detail": "unknown tool or bad arguments"}
        res = asyncio.run(self._call(self._urls[spec[0]], tool, clean))
        text = "".join(getattr(c, "text", "") for c in res.content)
        if res.is_error:
            kind = "unauthorized" if "unauthorized: " in text else "tool_error"
            return {"error": kind, "detail": text[:500]}
        if isinstance(res.structured_content, dict):
            return res.structured_content
        try:
            data = json.loads(text)
        except ValueError:
            return {"error": "tool_error", "detail": "non-JSON tool result"}
        return data if isinstance(data, dict) else {"error": "tool_error", "detail": "bad result"}


def tool_client_from_env(pool, case_id: str, run_id: str, *, allow_inprocess: bool = False,
                         signer=None):
    """``AGENT_TOOLS=http`` (default) or ``inprocess`` (only with APP_ENV=dev or when a caller,
    such as a test, passes ``allow_inprocess``). Over HTTP a fresh ES256 run token, scoped to
    the role's tools, is minted for each ``for_role`` call (once per agent step). ``signer`` is
    built once by the worker and reused; when omitted it is built from the environment."""
    mode = (os.environ.get("AGENT_TOOLS") or "http").strip().lower()
    if mode == "inprocess":
        if not (allow_inprocess or os.environ.get("APP_ENV") == "dev"):
            raise RuntimeError("AGENT_TOOLS=inprocess is allowed only with APP_ENV=dev")
        return InProcessToolClient(pool, load_scope(pool, case_id))
    if mode != "http":
        raise RuntimeError(f"AGENT_TOOLS must be http or inprocess, got {mode!r}")
    urls = {
        "ledger": os.environ.get("MCP_LEDGER_URL") or DEFAULT_URLS["ledger"],
        "vendor": os.environ.get("MCP_VENDOR_URL") or DEFAULT_URLS["vendor"],
        "docs": os.environ.get("MCP_DOCS_URL") or DEFAULT_URLS["docs"],
    }
    signer = signer if signer is not None else signer_from_env()

    def mint_for_role(role: str) -> str:
        return mint(case_id, str(run_id), role, ROLE_TOOLS[role], signer=signer)

    return HttpToolClient(urls, mint_for_role)


# ---- rendering tool results for the model -------------------------------------------------

_CLOSE = re.compile(r"</\s*untrusted_record", re.IGNORECASE)


def _attr(value: Any) -> str:
    return json.dumps(str(value), ensure_ascii=False)


def untrusted(source_type: Any, source_id: Any, body: str, page: int | None = None) -> str:
    attrs = f"source_type={_attr(source_type)} source_id={_attr(source_id)}"
    if page is not None:
        attrs += f" page={_attr(page)}"
    safe = _CLOSE.sub("<\\/untrusted_record", body)
    return f"<untrusted_record {attrs}>{safe}</untrusted_record>"


def _record(rec: dict, parts: list[str]) -> None:
    stype, sid = rec.get("source_type"), rec.get("source_id")
    pages = rec.get("pages")
    if stype == "document" and isinstance(pages, list):
        meta = {k: v for k, v in rec.items() if k != "pages"}
        parts.append(untrusted(stype, sid, canonical_json(meta).decode("utf-8")))
        for p in pages:
            if isinstance(p, dict):
                parts.append(untrusted(stype, sid, str(p.get("text", "")), p.get("page")))
        return
    parts.append(untrusted(stype, sid, canonical_json(rec).decode("utf-8")))


def render_result(result: dict) -> str:
    """Tool result as model input: every record wrapped as untrusted data; errors (written by
    our own code) as plain canonical JSON."""
    if not isinstance(result, dict) or "error" in result:
        return canonical_json(result).decode("utf-8")
    parts: list[str] = []
    if "source_type" in result and "source_id" in result:
        nested = result.get("records")
        if isinstance(nested, list):  # a citable listing: itself, then each of its records
            meta = {k: v for k, v in result.items() if k != "records"}
            _record(meta, parts)
            for r in nested:
                if isinstance(r, dict) and "source_type" in r and "source_id" in r:
                    _record(r, parts)
        else:
            _record(result, parts)
    elif isinstance(result.get("records"), list):
        for r in result["records"]:
            if isinstance(r, dict):
                _record(r, parts)
        meta = {k: v for k, v in result.items() if k != "records"}
        parts.append(canonical_json(meta).decode("utf-8"))
    else:
        parts.append(untrusted("unknown", "unknown", canonical_json(result).decode("utf-8")))
    return "\n".join(parts)
