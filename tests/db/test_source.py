from __future__ import annotations

from pathlib import Path

import pytest

from api.evidence import EvidenceIndex, InputMismatch
from db.source import load_inputs_to_db, read_inputs
from detection.run import hash_frame, load_inputs, run_detection, write_run
from scripts.synth import generate

INPUT_KEYS = ("payments", "vendors", "employees", "exclusions")


@pytest.fixture
def synth_run(tmp_path):
    d = tmp_path / "synth"
    d.mkdir()
    for name, df in generate(7).items():
        df.to_csv(d / f"{name}.csv", index=False)
    result = run_detection(load_inputs(d))
    write_run(result, tmp_path / "runs")
    return d, result


def _count(pool, table: str) -> int:
    with pool.connection() as conn:
        return conn.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"]


def test_round_trip_matches_manifest_hashes(clean_db, synth_run):
    d, result = synth_run
    load_inputs_to_db(clean_db, d, result.manifest)
    frames = read_inputs(clean_db)
    for k in INPUT_KEYS:
        assert hash_frame(frames[k]) == result.manifest["input_sha256"][k]


def test_evidence_from_db_equals_from_files(clean_db, synth_run):
    d, result = synth_run
    load_inputs_to_db(clean_db, d, result.manifest)
    from_db = EvidenceIndex.from_db(clean_db)
    from_files = EvidenceIndex(load_inputs(d))
    assert result.findings
    for f in result.findings:
        assert from_db.evidence(f) == from_files.evidence(f)


def test_mismatched_inputs_refused(clean_db, synth_run):
    d, result = synth_run
    load_inputs_to_db(clean_db, d, result.manifest)
    before = {t: _count(clean_db, t) for t in ("src_payments", "src_vendors")}
    path = Path(d / "payments.csv")
    lines = path.read_text().splitlines()
    cols = lines[0].split(",")
    row = lines[1].split(",")
    row[cols.index("amount")] = "99999.99"
    lines[1] = ",".join(row)
    path.write_text("\n".join(lines) + "\n")
    with pytest.raises(InputMismatch):
        load_inputs_to_db(clean_db, d, result.manifest)
    assert {t: _count(clean_db, t) for t in before} == before
    frames = read_inputs(clean_db)
    assert hash_frame(frames["payments"]) == result.manifest["input_sha256"]["payments"]


def test_reload_replaces_rows(clean_db, synth_run):
    d, result = synth_run
    load_inputs_to_db(clean_db, d, result.manifest)
    load_inputs_to_db(clean_db, d, result.manifest)
    inputs = load_inputs(d)
    for k in INPUT_KEYS:
        assert _count(clean_db, f"src_{k}") == len(inputs[k])
    assert _count(clean_db, "src_manifest") == 1
