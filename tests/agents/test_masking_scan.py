"""S9: nothing the pipeline produces carries a 9+ digit unmasked bank number.

The vendor tool already masks; this scans every MCP tool result, every ``agent_steps`` row and
every export file the pipeline tests produce, so a regression anywhere shows up here."""

from __future__ import annotations

import json
import re

import pytest

from agents import scripted
from agents.dossier_job import run_dossier
from common.masking import _LONG_DIGITS
from detection.normalize import norm_digits
from mcp_servers import docs, ledger, vendor
from tests.agents.test_pipeline import (  # noqa: F401 - fixtures and helpers
    _case,
    _deps,
    _start_run,
    checkpointer,
)
from tests.mcp_servers.conftest import world  # noqa: F401


def _bank_values(world) -> set[str]:  # noqa: F811
    with world.pool.connection() as conn:
        rows = conn.execute("SELECT bank_account FROM src_vendors UNION ALL"
                            " SELECT bank_account FROM src_employees").fetchall()
    return {norm_digits(r["bank_account"]) for r in rows if r["bank_account"]}


def _assert_clean(blob: str, banks: set[str], where: str) -> None:
    runs = _LONG_DIGITS.findall(blob)
    assert not runs, f"{where}: unmasked 9+ digit number(s) {runs[:3]}"
    squeezed = re.sub(r"[ -]", "", blob)
    leaked = [b for b in banks if b in squeezed]
    assert not leaked, f"{where}: a bank account number appears ({len(leaked)})"


def test_scanner_catches_a_planted_number(world):  # noqa: F811
    banks = _bank_values(world)
    assert banks
    with pytest.raises(AssertionError):
        _assert_clean("acct 123456789 here", banks, "planted")
    with pytest.raises(AssertionError):
        _assert_clean(f"acct {next(iter(banks))}", banks, "planted")


def test_no_unmasked_bank_number_in_any_tool_result(world):  # noqa: F811
    banks = _bank_values(world)
    calls = 0
    for f in world.findings:
        s = world.scope(f)
        results = []
        for vid in sorted(s.vendor_ids):
            results += [vendor.vendor_record(world.pool, s, vendor_id=vid),
                        vendor.exclusion_check(world.pool, s, vendor_id=vid),
                        vendor.employee_match(world.pool, s, vendor_id=vid),
                        ledger.vendor_payments(world.pool, s, vendor_id=vid)]
        for did in sorted(s.doc_ids):
            results += [vendor.compare_remit_to(world.pool, s, doc_id=did),
                        docs.read_document(world.pool, s, doc_id=did)]
        for pid in sorted(s.payment_ids):
            results += [ledger.get_payment(world.pool, s, payment_id=pid),
                        docs.list_documents(world.pool, s, payment_id=pid)]
        for r in results:
            _assert_clean(json.dumps(r, default=str), banks, f"tool result in {f.finding_id}")
            calls += 1
    assert calls > 100


def test_no_unmasked_bank_number_in_agent_steps(world, checkpointer):  # noqa: F811
    banks = _bank_values(world)
    f = _case(world, docs=True)
    job = _start_run(world.pool, f.finding_id)
    run_dossier(job, _deps(world.pool, checkpointer, scripted.oracle))
    with world.pool.connection() as conn:
        steps = conn.execute(
            "SELECT run_id, seq, request::text AS request, response::text AS response,"
            " error_class FROM agent_steps").fetchall()
        dossiers = conn.execute("SELECT body::text AS body, workpaper_md FROM dossiers"
                                ).fetchall()
    assert steps
    for r in steps:
        _assert_clean(f"{r['request']} {r['response']}", banks, f"agent_steps {r['seq']}")
    for r in dossiers:
        _assert_clean(f"{r['body']} {r['workpaper_md']}", banks, "dossier")
