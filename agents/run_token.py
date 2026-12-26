"""Short-lived HMAC run token binding an agent run to one case.

The token travels in the ``Authorization: Bearer`` header of every MCP request and is
never a tool argument, so the model never sees it. Format: ``base64url(payload).base64url(sig)``
where ``payload`` is canonical JSON ``{case_id, exp, run_id}`` and ``sig`` is HMAC-SHA256 of the
encoded payload.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import os
import time
from dataclasses import dataclass

SECRET_ENV = "MCP_RUN_TOKEN_SECRET"


class InvalidRunToken(Exception):
    """The token is malformed, forged, tampered with or expired."""


@dataclass(frozen=True)
class RunScope:
    case_id: str
    run_id: str


def secret_from_env() -> bytes:
    value = os.environ.get(SECRET_ENV)
    if not value:
        raise RuntimeError(f"{SECRET_ENV} is not set")
    return value.encode("utf-8")


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    try:
        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except (binascii.Error, ValueError) as exc:
        raise InvalidRunToken("malformed token") from exc


def _sign(secret: bytes, body: str) -> bytes:
    return hmac.new(secret, body.encode("ascii"), hashlib.sha256).digest()


def mint(
    case_id: str, run_id: str, *, secret: bytes, ttl_seconds: int = 900, now: float | None = None
) -> str:
    exp = int((time.time() if now is None else now) + ttl_seconds)
    payload = json.dumps(
        {"case_id": case_id, "exp": exp, "run_id": run_id},
        sort_keys=True, separators=(",", ":"), ensure_ascii=True,
    )
    body = _b64(payload.encode("utf-8"))
    return f"{body}.{_b64(_sign(secret, body))}"


def verify(token: str, *, secret: bytes, now: float | None = None) -> RunScope:
    if not isinstance(token, str) or token.count(".") != 1:
        raise InvalidRunToken("malformed token")
    body, sig = token.split(".")
    try:
        body.encode("ascii")
    except UnicodeEncodeError as exc:
        raise InvalidRunToken("malformed token") from exc
    if not hmac.compare_digest(_sign(secret, body), _unb64(sig)):
        raise InvalidRunToken("bad signature")
    try:
        payload = json.loads(_unb64(body))
        case_id, run_id, exp = payload["case_id"], payload["run_id"], payload["exp"]
    except (ValueError, KeyError, TypeError) as exc:
        raise InvalidRunToken("malformed token") from exc
    if not (isinstance(case_id, str) and isinstance(run_id, str) and isinstance(exp, int | float)):
        raise InvalidRunToken("malformed token")
    if (time.time() if now is None else now) >= exp:
        raise InvalidRunToken("token expired")
    return RunScope(case_id=case_id, run_id=run_id)
