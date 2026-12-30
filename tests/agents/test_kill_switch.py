from __future__ import annotations

import pytest

from agents import kill_switch
from agents.dossier_job import TERMINAL
from agents.gateway import ModelCallsDisabled, Outcome
from api.audit import AuditLog
from tests.agents.test_gateway import case_id, gateway, make_req, new_run, resp  # noqa: F401


def test_default_enabled(clean_db):
    assert kill_switch.model_calls_enabled(clean_db) == (True, None)


def test_disabled_blocks_next_call_with_one_kill_switch_row(clean_db, case_id):  # noqa: F811
    run = new_run(clean_db, case_id)
    calls = []
    gw = gateway(clean_db, lambda r: calls.append(r) or resp(20))
    kill_switch.set_model_calls(clean_db, AuditLog(clean_db), enabled=False,
                                actor="system:operator", reason="incident 42")
    with pytest.raises(ModelCallsDisabled):
        gw.call(run, case_id, make_req())
    assert calls == []
    with clean_db.connection() as conn:
        steps = conn.execute("SELECT outcome, tokens FROM agent_steps WHERE run_id = %s",
                             (run,)).fetchall()
        recs = conn.execute("SELECT detail FROM audit_log WHERE action = 'model_call'").fetchall()
    assert [(s["outcome"], s["tokens"]) for s in steps] == [(Outcome.kill_switch.value, 0)]
    assert len(recs) == 1
    assert recs[0]["detail"]["outcome"] == 503 and recs[0]["detail"]["attempt"] == "kill_switch"


def test_reenabled_lets_calls_through(clean_db, case_id):  # noqa: F811
    run = new_run(clean_db, case_id)
    gw = gateway(clean_db, lambda r: resp(20))
    audit = AuditLog(clean_db)
    kill_switch.set_model_calls(clean_db, audit, enabled=False, actor="a", reason="stop")
    with pytest.raises(ModelCallsDisabled):
        gw.call(run, case_id, make_req())
    kill_switch.set_model_calls(clean_db, audit, enabled=True, actor="a", reason="resume")
    assert kill_switch.model_calls_enabled(clean_db) == (True, "resume")
    assert gw.call(run, case_id, make_req()).stop_reason == "end_turn"


def test_set_writes_audit_record_and_validates_reason(clean_db):
    audit = AuditLog(clean_db)
    kill_switch.set_model_calls(clean_db, audit, enabled=False, actor="system:operator",
                                reason="why")
    rec = audit.read(kind="changes")[0]
    assert rec["action"] == "model_kill_switch" and rec["actor"] == "system:operator"
    assert rec["detail"]["enabled"] is False and rec["detail"]["reason"] == "why"
    with pytest.raises(ValueError):
        kill_switch.set_model_calls(clean_db, audit, enabled=True, actor="a", reason="  ")
    assert kill_switch.model_calls_enabled(clean_db) == (False, "why")


def test_terminal_run_fails_cleanly():
    assert (ModelCallsDisabled, "model calls are disabled") in TERMINAL


def test_cli(clean_db, database_url, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", database_url)
    assert kill_switch.main(["off", "--reason", "cli test"]) == 0
    assert kill_switch.model_calls_enabled(clean_db) == (False, "cli test")
    assert AuditLog(clean_db).read(kind="changes")[0]["actor"] == "system:operator"
    assert kill_switch.main(["on", "--reason", "done"]) == 0
    assert kill_switch.model_calls_enabled(clean_db)[0] is True


def test_mcp_reader_has_no_access(clean_db):
    with clean_db.connection() as conn:
        assert not conn.execute(
            "SELECT has_table_privilege('mcp_reader', 'runtime_settings', 'SELECT') AS ok"
        ).fetchone()["ok"]
