from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from api.evidence import EvidenceIndex, InputMismatch
from db.source import load_inputs_to_db, read_inputs
from detection.run import hash_frame, load_inputs, run_detection, write_run
from scripts.synth import generate
from tests.extracts import attested_dataset

KW = {"source": "test", "as_of": date(2026, 1, 1), "loaded_by": "system:test"}
INPUT_KEYS = ("payments", "vendors", "employees", "exclusions")


@pytest.fixture
def synth_run(tmp_path):
    d = tmp_path / "synth"
    d.mkdir()
    attested_dataset(generate(7), d)
    result = run_detection(load_inputs(d))
    write_run(result, tmp_path / "runs")
    return d, result


def _count(pool, table: str) -> int:
    with pool.connection() as conn:
        return conn.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"]


def test_round_trip_matches_manifest_hashes(clean_db, synth_run):
    d, result = synth_run
    load_inputs_to_db(clean_db, d, result.manifest, **KW)
    frames = read_inputs(clean_db)
    for k in INPUT_KEYS:
        assert hash_frame(frames[k]) == result.manifest["input_sha256"][k]


def test_evidence_from_db_equals_from_files(clean_db, synth_run):
    d, result = synth_run
    load_inputs_to_db(clean_db, d, result.manifest, **KW)
    from_db = EvidenceIndex.from_db(clean_db)
    from_files = EvidenceIndex(load_inputs(d))
    assert result.findings
    for f in result.findings:
        assert from_db.evidence(f) == from_files.evidence(f)


def test_mismatched_inputs_refused(clean_db, synth_run):
    d, result = synth_run
    load_inputs_to_db(clean_db, d, result.manifest, **KW)
    before = {t: _count(clean_db, t) for t in ("src_payments", "src_vendors")}
    path = Path(d / "payments.csv")
    lines = path.read_text().splitlines()
    cols = lines[0].split(",")
    row = lines[1].split(",")
    row[cols.index("amount")] = "99999.99"
    lines[1] = ",".join(row)
    path.write_text("\n".join(lines) + "\n")
    with pytest.raises(InputMismatch):
        load_inputs_to_db(clean_db, d, result.manifest, **KW)
    assert {t: _count(clean_db, t) for t in before} == before
    frames = read_inputs(clean_db)
    assert hash_frame(frames["payments"]) == result.manifest["input_sha256"]["payments"]


def test_reload_replaces_rows(clean_db, synth_run):
    d, result = synth_run
    load_inputs_to_db(clean_db, d, result.manifest, **KW)
    load_inputs_to_db(clean_db, d, result.manifest, **KW)
    inputs = load_inputs(d)
    for k in INPUT_KEYS:
        assert _count(clean_db, f"src_{k}") == len(inputs[k])
    assert _count(clean_db, "src_manifest") == 1


def test_load_writes_extract_and_audit_record(clean_db, synth_run):
    from api.audit import AuditLog

    d, result = synth_run
    extract_id = load_inputs_to_db(clean_db, d, result.manifest, **KW)
    with clean_db.connection() as conn:
        rows = conn.execute("SELECT * FROM data_extracts").fetchall()
    assert len(rows) == 1 and rows[0]["extract_id"] == extract_id
    assert rows[0]["source"] == "test" and rows[0]["loaded_by"] == "system:test"
    assert rows[0]["input_sha256"] == result.manifest["input_sha256"]
    assert rows[0]["tie_out"]["payments"]["ok"] is True
    records = [r for r in AuditLog(clean_db).read() if r["action"] == "data_extract_loaded"]
    assert len(records) == 1
    detail = records[0]["detail"]
    assert detail["extract_id"] == str(extract_id)
    assert detail["input_sha256"] == result.manifest["input_sha256"]


def test_row_removed_and_hash_resigned_is_refused_for_tie_out(clean_db, synth_run):
    d, _ = synth_run
    path = Path(d / "payments.csv")
    lines = path.read_text().splitlines()
    path.write_text("\n".join(lines[:5] + lines[6:]) + "\n")  # one row removed
    resigned = run_detection(load_inputs(d)).manifest  # hashes now match the edited file
    with pytest.raises(InputMismatch, match="control totals do not tie out"):
        load_inputs_to_db(clean_db, d, resigned, **KW)
    assert _count(clean_db, "src_payments") == 0
    assert _count(clean_db, "data_extracts") == 0
    from api.audit import AuditLog
    assert not [r for r in AuditLog(clean_db).read() if r["action"] == "data_extract_loaded"]
