"""The only code path that calls a model. Enforces spend caps and writes the audit trail.

Prompts and responses are stored in ``agent_steps`` (synthetic data only); the audit log
holds content hashes, never content.
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, date, datetime
from enum import StrEnum
from typing import Any

import httpx
from psycopg.types.json import Jsonb

from agents.kill_switch import model_calls_enabled
from agents.providers import (
    ModelRequest,
    ModelResponse,
    Provider,
    request_body_bytes,
    request_key,
    usage_tokens,
)
from api.audit import AuditLog, canonical_json
from db.tx import bound


class Outcome(StrEnum):
    ok = "ok"
    refusal = "refusal"
    provider_error = "provider_error"
    timeout = "timeout"
    budget_denied = "budget_denied"
    daily_cap_denied = "daily_cap_denied"
    kill_switch = "kill_switch"
    unknown_tool = "unknown_tool"
    tool_exception = "tool_exception"
    tool_error = "tool_error"


# HTTP-like status recorded in the audit detail for each failure outcome.
FAILURE_STATUS = {
    Outcome.provider_error: 502,
    Outcome.timeout: 504,
    Outcome.budget_denied: 429,
    Outcome.daily_cap_denied: 429,
    Outcome.kill_switch: 503,
    Outcome.unknown_tool: 404,
    Outcome.tool_exception: 500,
}


def classify_provider_error(exc: BaseException) -> Outcome:
    timeouts: tuple[type[BaseException], ...] = (httpx.TimeoutException, TimeoutError)
    try:
        import anthropic

        timeouts += (anthropic.APITimeoutError,)
    except ImportError:  # pragma: no cover
        pass
    return Outcome.timeout if isinstance(exc, timeouts) else Outcome.provider_error


class BudgetExceeded(Exception):
    pass


class DailyCapReached(Exception):
    pass


class ModelRefusal(Exception):
    pass


class ModelCallsDisabled(Exception):
    pass


def utc_today() -> date:
    return datetime.now(UTC).date()


def _sha(obj: Any) -> str:
    return hashlib.sha256(canonical_json(obj)).hexdigest()


def daily_tokens_used(pool, day: date) -> int:
    with pool.connection() as conn:
        row = conn.execute("SELECT tokens FROM token_usage_daily WHERE day = %s", (day,)).fetchone()
    return int(row["tokens"]) if row else 0


class Gateway:
    def __init__(
        self,
        pool,
        provider: Provider,
        audit: AuditLog,
        *,
        run_budget: int,
        daily_cap: int,
        today: Callable[[], date] = utc_today,
    ):
        self._pool = pool
        self._provider = provider
        self._audit = audit
        self._run_budget = run_budget
        self._daily_cap = daily_cap
        self._today = today

    def _run_tokens(self, run_id) -> int:
        with self._pool.connection() as conn:
            row = conn.execute(
                "SELECT tokens_used FROM agent_runs WHERE run_id = %s", (run_id,)
            ).fetchone()
        if row is None:
            raise LookupError(f"unknown run {run_id}")
        return int(row["tokens_used"])

    @staticmethod
    def _next_seq(conn, run_id) -> int:
        """Next step number for the run, taken under a row lock on agent_runs."""
        conn.execute("SELECT 1 FROM agent_runs WHERE run_id = %s FOR UPDATE", (run_id,))
        row = conn.execute(
            "SELECT COALESCE(MAX(seq), 0) + 1 AS n FROM agent_steps WHERE run_id = %s", (run_id,)
        ).fetchone()
        return int(row["n"])

    def _record_failure(
        self, run_id, case_id: str, req: ModelRequest, outcome: Outcome,
        exc: BaseException | None = None,
    ) -> None:
        """Step row, audit record and any token accounting in one transaction of their own,
        so a caller's rollback cannot remove the evidence. Class name and status only."""
        error_class = type(exc).__name__ if exc is not None else None
        status = getattr(exc, "status_code", None)
        usage = getattr(exc, "usage", None)
        usage = usage if isinstance(usage, dict) else {}
        tokens = usage_tokens(usage)
        input_tokens = int(usage.get("input_tokens") or 0)
        output_tokens = int(usage.get("output_tokens") or 0)
        estimated = False
        if outcome is Outcome.timeout and tokens == 0:
            # A timed-out call may still be billed: charge an upper estimate (RB6).
            tokens = req.max_tokens + math.ceil(len(request_body_bytes(req)) / 3)
            estimated = True
        denial = exc is None or outcome in (
            Outcome.budget_denied, Outcome.daily_cap_denied, Outcome.kill_switch
        )
        request = {"role": req.role, "model": req.model} if denial else asdict(req)
        req_sha = _sha(request) if denial else request_key(req)
        detail: dict[str, Any] = {
            "outcome": FAILURE_STATUS[outcome],
            "attempt": outcome.value,
            "run_id": str(run_id),
            "model": req.model,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "tokens": tokens,
            "request_sha256": req_sha,
        }
        if estimated:
            detail["tokens_estimated"] = True
        if error_class:
            detail["error_class"] = error_class
        if isinstance(status, int):
            detail["http_status"] = status
        with self._pool.connection() as conn:
            seq = self._next_seq(conn, run_id)
            conn.execute(
                "INSERT INTO agent_steps (run_id, seq, agent, kind, model, request, response,"
                " input_tokens, output_tokens, tokens, request_sha256, outcome, error_class)"
                " VALUES (%s, %s, %s, 'model', %s, %s, NULL, %s, %s, %s, %s, %s, %s)",
                (run_id, seq, req.role, req.model, Jsonb(request), input_tokens, output_tokens,
                 tokens, req_sha, outcome.value, error_class),
            )
            if tokens:
                conn.execute(
                    "UPDATE agent_runs SET tokens_used = tokens_used + %s, updated_at = now()"
                    " WHERE run_id = %s",
                    (tokens, run_id),
                )
                conn.execute(
                    "INSERT INTO token_usage_daily (day, tokens) VALUES (%s, %s)"
                    " ON CONFLICT (day) DO UPDATE"
                    " SET tokens = token_usage_daily.tokens + EXCLUDED.tokens",
                    (self._today(), tokens),
                )
            with bound(conn):
                self._audit.append(f"agent:{req.role}", "model_call", case_id, detail)

    def call(self, run_id, case_id: str, req: ModelRequest) -> ModelResponse:
        enabled, _ = model_calls_enabled(self._pool)
        if not enabled:
            self._record_failure(run_id, case_id, req, Outcome.kill_switch)
            raise ModelCallsDisabled(f"model calls are disabled (run {run_id})")
        used = self._run_tokens(run_id)
        if used >= self._run_budget:
            self._record_failure(run_id, case_id, req, Outcome.budget_denied)
            raise BudgetExceeded(f"run {run_id} used {used} of {self._run_budget} tokens")
        day = self._today()
        # The cap only blocks runs that have not started; started runs finish (spec 4.4).
        if used == 0 and daily_tokens_used(self._pool, day) >= self._daily_cap:
            self._record_failure(run_id, case_id, req, Outcome.daily_cap_denied)
            raise DailyCapReached(f"daily token cap {self._daily_cap} reached for {day}")

        try:
            resp = self._provider.complete(req)
        except Exception as exc:
            self._record_failure(run_id, case_id, req, classify_provider_error(exc), exc)
            raise

        usage = resp.usage or {}
        tokens = usage_tokens(usage)
        input_tokens = int(usage.get("input_tokens") or 0)
        output_tokens = int(usage.get("output_tokens") or 0)
        refused = resp.stop_reason == "refusal"
        req_sha = request_key(req)
        resp_body = {"content": resp.content, "stop_reason": resp.stop_reason, "usage": usage}
        resp_sha = _sha(resp_body)
        with self._pool.connection() as conn:
            seq = self._next_seq(conn, run_id)
            conn.execute(
                "INSERT INTO agent_steps (run_id, seq, agent, kind, model, request, response,"
                " input_tokens, output_tokens, tokens, request_sha256, outcome)"
                " VALUES (%s, %s, %s, 'model', %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    run_id, seq, req.role, req.model, Jsonb(asdict(req)), Jsonb(resp_body),
                    input_tokens, output_tokens, tokens, req_sha,
                    Outcome.refusal.value if refused else Outcome.ok.value,
                ),
            )
            conn.execute(
                "UPDATE agent_runs SET tokens_used = tokens_used + %s, updated_at = now()"
                " WHERE run_id = %s",
                (tokens, run_id),
            )
            conn.execute(
                "INSERT INTO token_usage_daily (day, tokens) VALUES (%s, %s)"
                " ON CONFLICT (day) DO UPDATE"
                " SET tokens = token_usage_daily.tokens + EXCLUDED.tokens",
                (day, tokens),
            )
            with bound(conn):
                self._audit.append(
                    f"agent:{req.role}",
                    "model_call",
                    case_id,
                    {
                        "outcome": "refusal" if refused else 200,
                        "attempt": (Outcome.refusal if refused else Outcome.ok).value,
                        "run_id": str(run_id),
                        "model": req.model,
                        "input_tokens": input_tokens,
                        "output_tokens": output_tokens,
                        "tokens": tokens,
                        "request_sha256": req_sha,
                        "response_sha256": resp_sha,
                    },
                )
        if refused:
            raise ModelRefusal(f"model refused (run {run_id}, role {req.role})")
        return resp

    def record_tool(
        self, run_id, case_id: str, role: str, tool: str, args: Any, result: Any, outcome: int,
        *, attempt: Outcome | None = None, error_class: str | None = None,
    ) -> None:
        if attempt is None:
            attempt = Outcome.ok if outcome == 200 else Outcome.tool_error
        args_sha, result_sha = _sha(args), _sha(result)
        sources = result.get("sources") if isinstance(result, dict) else None
        source_count = len(sources) if isinstance(sources, list) else 0
        with self._pool.connection() as conn:
            seq = self._next_seq(conn, run_id)
            conn.execute(
                "INSERT INTO agent_steps (run_id, seq, agent, kind, tool, request, response,"
                " request_sha256, outcome, error_class) VALUES (%s, %s, %s, 'tool', %s, %s, %s, %s, %s, %s)",
                (run_id, seq, role, tool, Jsonb(args), Jsonb(result), args_sha, str(outcome),
                 error_class),
            )
            detail: dict[str, Any] = {
                "outcome": outcome,
                "attempt": attempt.value,
                "run_id": str(run_id),
                "tool": tool,
                "args_sha256": args_sha,
                "result_sha256": result_sha,
                "source_count": source_count,
            }
            if error_class:
                detail["error_class"] = error_class
            with bound(conn):
                self._audit.append(f"agent:{role}", "tool_call", case_id, detail)
