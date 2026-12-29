from __future__ import annotations

from datetime import date

import pytest

from api.cases import CaseStore
from db.documents import load_documents
from db.source import load_inputs_to_db
from detection.run import load_inputs, run_detection
from mcp_servers.scope import load_scope
from scripts.synth import attest_outputs, generate
from scripts.synth_docs import generate_documents
from tests.extracts import attested_dataset


class World:
    def __init__(self, pool, findings, data) -> None:
        self.pool = pool
        self.findings = findings
        self.data = data

    def dup_case(self, n: int = 0):
        return [f for f in self.findings if f.rule_id == "DUP_PAY"][n]

    def scope(self, finding):
        return load_scope(self.pool, finding.finding_id)

    def other_case(self, finding):
        """A finding sharing no vendor and no payment with ``finding``."""
        mine = self.scope(finding)
        for f in self.findings:
            if f.finding_id == finding.finding_id:
                continue
            s = self.scope(f)
            if s.payment_ids and not (s.vendor_ids & mine.vendor_ids) and s.doc_ids:
                return f
        raise AssertionError("no disjoint case")


@pytest.fixture
def world(clean_db, tmp_path):
    data = generate(7)
    inp = tmp_path / "synth"
    inp.mkdir()
    attested_dataset(data, inp)
    result = run_detection(load_inputs(inp))
    extract_id = load_inputs_to_db(clean_db, inp, result.manifest, source="test", as_of=date(2026, 1, 1), loaded_by="system:test")
    out = tmp_path / "docs"
    generate_documents(data, seed=7, out_dir=out)
    attest_outputs(inp, out)
    load_documents(clean_db, out)
    CaseStore.from_findings(clean_db, result.findings, {}, extract_id)
    return World(clean_db, result.findings, data)
