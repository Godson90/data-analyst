from __future__ import annotations

import contextlib
import uuid
from datetime import date
from decimal import Decimal

import httpx
import pytest

from agents.gateway import (
    BudgetExceeded,
    DailyCapReached,
    Gateway,
    ModelRefusal,
    Outcome,
    daily_tokens_used,
)
from agents.providers import ModelRequest, ModelResponse, ScriptedProvider, request_body_bytes
from api.audit import AuditLog
from api.cases import CaseStore
from detection.models import Finding

DAY1, DAY2 = date(2026, 1, 1), date(2026, 1, 2)


def make_req(**kw) -> ModelRequest:
    base = {
        "role": "triage", "model": "claude-sonnet-5-5", "system": "SECRET-SYSTEM-TEXT",
        "messages": [{"role": "user", "content": "SECRET-USER-TEXT"}], "tools": None,
        "output_schema": None, "effort": "low", "max_tokens": 16000,
    }
    base.update(kw)
    return ModelRequest(**base)


def resp(tokens: int, stop="end_turn", **extra) -> ModelResponse:
    usage = {"input_tokens": tokens - 10, "output_tokens": 10, **extra}
    return ModelResponse([{"type": "text", "text": "SECRET-ANSWER"}], stop, usage)


@pytest.fixture
def case_id(clean_db):
    f = Finding("r1", "1", "vendor", "v1", ("e1",), Decimal(10), "reason text", 0.5)
    from tests.extracts import make_extract

    CaseStore(clean_db).seed([f], {}, make_extract(clean_db))
    return f.finding_id


def new_run(pool, case_id, tokens=0) -> uuid.UUID:
    run_id = uuid.uuid4()
    with pool.connection() as conn:
        conn.execute(
            "INSERT INTO agent_runs (run_id, case_id, requested_by, tokens_used)"
            " VALUES (%s, %s, 'auditor-1', %s)",
            (run_id, case_id, tokens),
        )
    return run_id


def gateway(pool, responder, *, budget=150_000, cap=3_000_000, today=lambda: DAY1):
    return Gateway(pool, ScriptedProvider(responder), AuditLog(pool),
                   run_budget=budget, daily_cap=cap, today=today)


def test_call_records_step_usage_and_audit_hash_only(clean_db, case_id):
    run = new_run(clean_db, case_id)
    gw = gateway(clean_db, lambda r: resp(100, cache_read_input_tokens=5))
    out = gw.call(run, case_id, make_req())
    assert out.stop_reason == "end_turn"
    with clean_db.connection() as conn:
        step = conn.execute("SELECT * FROM agent_steps WHERE run_id = %s", (run,)).fetchone()
        used = conn.execute("SELECT tokens_used FROM agent_runs WHERE run_id = %s",
                            (run,)).fetchone()["tokens_used"]
        audit = conn.execute("SELECT * FROM audit_log").fetchall()
    assert (step["seq"], step["kind"], step["agent"], step["outcome"]) == (1, "model", "triage", "ok")
    assert step["tokens"] == 105 and step["input_tokens"] == 90 and step["output_tokens"] == 10
    assert step["request"]["system"] == "SECRET-SYSTEM-TEXT"
    assert used == 105 and daily_tokens_used(clean_db, DAY1) == 105
    assert len(audit) == 1
    rec = audit[0]
    assert rec["actor"] == "agent:triage" and rec["action"] == "model_call"
    assert rec["target"] == case_id
    d = rec["detail"]
    assert d["outcome"] == 200 and d["run_id"] == str(run) and d["tokens"] == 105
    assert len(d["request_sha256"]) == 64 and len(d["response_sha256"]) == 64
    flat = str(rec)
    assert "SECRET" not in flat and "system" not in d and "messages" not in d


def test_seq_increments_per_run(clean_db, case_id):
    run = new_run(clean_db, case_id)
    gw = gateway(clean_db, lambda r: resp(20))
    gw.call(run, case_id, make_req())
    gw.record_tool(run, case_id, "vendor", "lookup", {"a": 1}, {"sources": [1, 2]}, 200)
    gw.call(run, case_id, make_req())
    with clean_db.connection() as conn:
        rows = conn.execute("SELECT seq, kind FROM agent_steps WHERE run_id = %s ORDER BY seq",
                            (run,)).fetchall()
        tool_audit = conn.execute(
            "SELECT detail FROM audit_log WHERE action = 'tool_call'").fetchone()["detail"]
    assert [(r["seq"], r["kind"]) for r in rows] == [(1, "model"), (2, "tool"), (3, "model")]
    assert tool_audit["source_count"] == 2 and tool_audit["tool"] == "lookup"
    assert set(tool_audit) == {"outcome", "attempt", "run_id", "tool", "args_sha256", "result_sha256",
                               "source_count"}


def test_run_budget_checked_before_call(clean_db, case_id):
    run = new_run(clean_db, case_id, tokens=150_000)
    calls = []
    gw = gateway(clean_db, lambda r: calls.append(r) or resp(20))
    with pytest.raises(BudgetExceeded):
        gw.call(run, case_id, make_req())
    assert calls == []


def test_call_that_crosses_budget_completes_then_next_raises(clean_db, case_id):
    run = new_run(clean_db, case_id)
    gw = gateway(clean_db, lambda r: resp(120), budget=100)
    gw.call(run, case_id, make_req())
    with pytest.raises(BudgetExceeded):
        gw.call(run, case_id, make_req())


def test_daily_cap_resets_at_utc_midnight(clean_db, case_id):
    day = {"d": DAY1}
    gw = gateway(clean_db, lambda r: resp(120), cap=100, today=lambda: day["d"])
    gw.call(new_run(clean_db, case_id), case_id, make_req())
    with pytest.raises(DailyCapReached):
        gw.call(new_run(clean_db, case_id), case_id, make_req())
    day["d"] = DAY2
    gw.call(new_run(clean_db, case_id), case_id, make_req())
    assert daily_tokens_used(clean_db, DAY1) == 120 and daily_tokens_used(clean_db, DAY2) == 120


def test_started_run_finishes_past_daily_cap(clean_db, case_id):
    started = new_run(clean_db, case_id)
    gw = gateway(clean_db, lambda r: resp(120), cap=100)
    gw.call(started, case_id, make_req())  # cap now reached
    gw.call(started, case_id, make_req())  # still allowed: run in progress
    with pytest.raises(DailyCapReached):
        gw.call(new_run(clean_db, case_id), case_id, make_req())


def test_refusal_recorded_then_raises(clean_db, case_id):
    run = new_run(clean_db, case_id)
    gw = gateway(clean_db, lambda r: resp(30, stop="refusal"))
    with pytest.raises(ModelRefusal):
        gw.call(run, case_id, make_req())
    with clean_db.connection() as conn:
        step = conn.execute("SELECT outcome FROM agent_steps WHERE run_id = %s",
                            (run,)).fetchone()
        n = conn.execute("SELECT count(*) AS n FROM audit_log").fetchone()["n"]
    assert step["outcome"] == "refusal" and n == 1


class _Status(Exception):
    status_code = 529


def _boom(exc):
    def f(r):
        raise exc
    return f


def _rows(pool):
    with pool.connection() as conn:
        steps = conn.execute("SELECT * FROM agent_steps ORDER BY id").fetchall()
        audit = conn.execute("SELECT * FROM audit_log ORDER BY seq").fetchall()
    return steps, audit


def _call_then_rollback(gw, run, case_id):
    """The call happens inside a caller transaction that then rolls back."""
    with pytest.raises(RuntimeError, match="caller rollback"), gw._pool.connection():
        with contextlib.suppress(Exception):
            gw.call(run, case_id, make_req())
        raise RuntimeError("caller rollback")


FAILURES = [
    ("provider_error", _boom(RuntimeError("secret msg")), 502, "RuntimeError", None),
    ("provider_error", _boom(_Status("secret msg")), 502, "_Status", 529),
    ("timeout", _boom(httpx.ReadTimeout("secret msg")), 504, "ReadTimeout", None),
    ("timeout", _boom(TimeoutError("secret msg")), 504, "TimeoutError", None),
]


@pytest.mark.parametrize(("attempt", "responder", "status", "cls", "http"), FAILURES)
def test_provider_failures_are_recorded(clean_db, case_id, attempt, responder, status, cls, http):
    run = new_run(clean_db, case_id)
    gw = gateway(clean_db, responder)
    _call_then_rollback(gw, run, case_id)
    steps, audit = _rows(clean_db)
    assert len(steps) == 1 and len(audit) == 1
    assert (steps[0]["outcome"], steps[0]["error_class"], steps[0]["kind"]) == (
        attempt, cls, "model")
    assert steps[0]["response"] is None
    d = audit[0]["detail"]
    assert (d["attempt"], d["outcome"], d["error_class"]) == (attempt, status, cls)
    assert d.get("http_status") == http
    assert "secret msg" not in str(steps) + str(audit)


def test_provider_error_reraises_original(clean_db, case_id):
    run = new_run(clean_db, case_id)
    with pytest.raises(RuntimeError, match="down"):
        gateway(clean_db, _boom(RuntimeError("down"))).call(run, case_id, make_req())


def test_timeout_after_partial_usage_is_one_row(clean_db, case_id):
    run = new_run(clean_db, case_id)

    def slow(r):
        exc = httpx.ReadTimeout("t")
        exc.usage = {"input_tokens": 40, "output_tokens": 5}
        raise exc

    gw = gateway(clean_db, slow)
    with pytest.raises(httpx.ReadTimeout):
        gw.call(run, case_id, make_req())
    steps, audit = _rows(clean_db)
    assert len(steps) == 1 and len(audit) == 1
    assert steps[0]["outcome"] == "timeout" and steps[0]["tokens"] == 45
    with clean_db.connection() as conn:
        used = conn.execute("SELECT tokens_used FROM agent_runs WHERE run_id = %s",
                            (run,)).fetchone()["tokens_used"]
    assert used == 45 and daily_tokens_used(clean_db, DAY1) == 45


def test_timeout_charges_upper_estimate(clean_db, case_id):
    run = new_run(clean_db, case_id)
    gw = gateway(clean_db, _boom(httpx.ReadTimeout("t")))
    req = make_req(max_tokens=1000, messages=[{"role": "user", "content": "x" * 3000}])
    expected = 1000 + -(-len(request_body_bytes(req)) // 3)
    assert expected > 2000  # body is a little over 3000 bytes
    with pytest.raises(httpx.ReadTimeout):
        gw.call(run, case_id, req)
    steps, audit = _rows(clean_db)
    assert len(steps) == 1 and steps[0]["outcome"] == "timeout"
    assert steps[0]["tokens"] == expected
    assert audit[0]["detail"]["tokens_estimated"] is True
    assert audit[0]["detail"]["tokens"] == expected
    with clean_db.connection() as conn:
        used = conn.execute("SELECT tokens_used FROM agent_runs WHERE run_id = %s",
                            (run,)).fetchone()["tokens_used"]
    assert used == expected and daily_tokens_used(clean_db, DAY1) == expected


def test_non_timeout_error_without_usage_is_not_estimated(clean_db, case_id):
    run = new_run(clean_db, case_id)
    with pytest.raises(RuntimeError):
        gateway(clean_db, _boom(RuntimeError("down"))).call(run, case_id, make_req())
    steps, audit = _rows(clean_db)
    assert steps[0]["tokens"] == 0 and "tokens_estimated" not in audit[0]["detail"]


def test_budget_denial_recorded_without_content(clean_db, case_id):
    run = new_run(clean_db, case_id, tokens=150_000)
    gw = gateway(clean_db, lambda r: resp(20))
    with pytest.raises(BudgetExceeded):
        gw.call(run, case_id, make_req())
    steps, audit = _rows(clean_db)
    assert len(steps) == 1 and len(audit) == 1
    assert steps[0]["outcome"] == Outcome.budget_denied and steps[0]["kind"] == "model"
    assert steps[0]["request"] == {"role": "triage", "model": "claude-sonnet-5-5"}
    assert audit[0]["detail"]["attempt"] == "budget_denied" and audit[0]["detail"]["outcome"] == 429
    assert "SECRET" not in str(steps) + str(audit)


def test_daily_cap_denial_recorded(clean_db, case_id):
    gw = gateway(clean_db, lambda r: resp(120), cap=100)
    gw.call(new_run(clean_db, case_id), case_id, make_req())
    run2 = new_run(clean_db, case_id)
    with pytest.raises(DailyCapReached):
        gw.call(run2, case_id, make_req())
    steps, audit = _rows(clean_db)
    assert [s["outcome"] for s in steps] == ["ok", "daily_cap_denied"]
    assert audit[-1]["detail"]["attempt"] == "daily_cap_denied"
    assert audit[-1]["detail"]["outcome"] == 429


def test_denial_survives_caller_rollback(clean_db, case_id):
    run = new_run(clean_db, case_id, tokens=150_000)
    _call_then_rollback(gateway(clean_db, lambda r: resp(20)), run, case_id)
    steps, audit = _rows(clean_db)
    assert len(steps) == 1 and len(audit) == 1


def test_refusal_keeps_existing_outcome(clean_db, case_id):
    run = new_run(clean_db, case_id)
    gw = gateway(clean_db, lambda r: resp(30, stop="refusal"))
    with pytest.raises(ModelRefusal):
        gw.call(run, case_id, make_req())
    _, audit = _rows(clean_db)
    assert audit[0]["detail"]["outcome"] == "refusal"
    assert audit[0]["detail"]["attempt"] == "refusal"


def test_tool_failures_recorded(clean_db, case_id):
    run = new_run(clean_db, case_id)
    gw = gateway(clean_db, lambda r: resp(20))
    gw.record_tool(run, case_id, "vendor", "nope", {}, {"error": "unknown_tool"}, 404,
                   attempt=Outcome.unknown_tool)
    gw.record_tool(run, case_id, "vendor", "lookup", {}, {"error": "tool_exception"}, 500,
                   attempt=Outcome.tool_exception, error_class="ValueError")
    gw.record_tool(run, case_id, "vendor", "lookup", {}, {"error": "bad"}, 400)
    steps, audit = _rows(clean_db)
    assert [a["detail"]["attempt"] for a in audit] == [
        "unknown_tool", "tool_exception", "tool_error"]
    assert [a["detail"]["outcome"] for a in audit] == [404, 500, 400]
    assert audit[1]["detail"]["error_class"] == "ValueError"
    assert steps[1]["error_class"] == "ValueError"
