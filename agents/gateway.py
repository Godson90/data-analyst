"""The only code path that calls a model. Enforces spend caps and writes the audit trail.

Prompts and responses are stored in ``agent_steps`` (synthetic data only); the audit log
holds content hashes, never content.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, date, datetime
from typing import Any

from psycopg.types.json import Jsonb

from agents.providers import (
    ModelRequest,
    ModelResponse,
    Provider,
    request_key,
    usage_tokens,
)
from api.audit import AuditLog, canonical_json
from db.tx import bound


class BudgetExceeded(Exception):
    pass


class DailyCapReached(Exception):
    pass


class ModelRefusal(Exception):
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

    def call(self, run_id, case_id: str, req: ModelRequest) -> ModelResponse:
        used = self._run_tokens(run_id)
        if used >= self._run_budget:
            raise BudgetExceeded(f"run {run_id} used {used} of {self._run_budget} tokens")
        day = self._today()
        # The cap only blocks runs that have not started; started runs finish (spec 4.4).
        if used == 0 and daily_tokens_used(self._pool, day) >= self._daily_cap:
            raise DailyCapReached(f"daily token cap {self._daily_cap} reached for {day}")

        resp = self._provider.complete(req)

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
                    "refusal" if refused else "ok",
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
        self, run_id, case_id: str, role: str, tool: str, args: Any, result: Any, outcome: int
    ) -> None:
        args_sha, result_sha = _sha(args), _sha(result)
        sources = result.get("sources") if isinstance(result, dict) else None
        source_count = len(sources) if isinstance(sources, list) else 0
        with self._pool.connection() as conn:
            seq = self._next_seq(conn, run_id)
            conn.execute(
                "INSERT INTO agent_steps (run_id, seq, agent, kind, tool, request, response,"
                " request_sha256, outcome) VALUES (%s, %s, %s, 'tool', %s, %s, %s, %s, %s)",
                (run_id, seq, role, tool, Jsonb(args), Jsonb(result), args_sha, str(outcome)),
            )
            with bound(conn):
                self._audit.append(
                    f"agent:{role}",
                    "tool_call",
                    case_id,
                    {
                        "outcome": outcome,
                        "run_id": str(run_id),
                        "tool": tool,
                        "args_sha256": args_sha,
                        "result_sha256": result_sha,
                        "source_count": source_count,
                    },
                )
