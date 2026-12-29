from __future__ import annotations

import json
import shutil
from datetime import date

import pytest

from common.attestation import AttestationError, verify_attestation
from db.source import load_inputs_to_db
from detection.run import load_inputs, run_detection
from scripts.attest_synthetic import attest, luhn, main
from scripts.synth import MANIFEST_FILE, attest_outputs, write_generator_manifest

KW = {"source": "test", "as_of": date(2026, 1, 1), "loaded_by": "system:test"}
LUHN_16 = "4111111111111111"  # a well-known test number; passes Luhn
NOT_LUHN_16 = "4111111111111112"
SSN = "123-45-6789"


@pytest.fixture(scope="module")
def generated(tmp_path_factory):
    root = tmp_path_factory.mktemp("attest")
    from scripts.synth import main as synth_main

    synth_main(["--out", str(root / "s"), "--docs-out", str(root / "d"), "--payments", "300"])
    return root


@pytest.fixture
def work(generated, tmp_path):
    shutil.copytree(generated / "s", tmp_path / "s")
    shutil.copytree(generated / "d", tmp_path / "d")
    return tmp_path / "s", tmp_path / "d"


def _plant(inp, table, column, value, *, rehash=True):
    """Overwrite the first value of ``column`` in ``table.csv``; keep the manifest in step
    unless ``rehash`` is False (a tampered file)."""
    import pandas as pd

    df = pd.read_csv(inp / f"{table}.csv", dtype=str, keep_default_na=False)
    df.loc[0, column] = value
    df.to_csv(inp / f"{table}.csv", index=False)
    if rehash:
        write_generator_manifest(inp, name="scripts.synth", seed=7, row_counts={})


def _checks(att) -> set[str]:
    return {f["check"] for f in att["findings"]}


def test_manifest_written_by_generator(generated):
    m = json.loads((generated / "s" / MANIFEST_FILE).read_text())
    assert m["generator"] == "scripts.synth" and m["seed"] == 7 and m["version"]
    assert m["row_counts"]["vendors"] > 0 and "payments.csv" in m["file_sha256"]
    dm = json.loads((generated / "d" / MANIFEST_FILE).read_text())
    assert dm["generator"] == "scripts.synth_docs" and dm["row_counts"]["documents"] > 0
    assert any(k.endswith(".pdf") for k in dm["file_sha256"])


def test_passes_on_freshly_generated_data(work):
    inp, docs = work
    att = attest(inp, docs)
    assert att["passed"] and att["findings"] == []
    assert att["counts"]["documents"] > 0 and att["file_sha256"]["payments.csv"]
    assert att["generator_manifest"]["generator"] == "scripts.synth"


def test_luhn_helper():
    assert luhn(LUHN_16) and not luhn(NOT_LUHN_16)


def test_fails_on_luhn_valid_number(work):
    inp, _ = work
    _plant(inp, "vendors", "address", f"Acct {LUHN_16} Main")
    att = attest(inp)
    assert not att["passed"] and _checks(att) == {"luhn"}
    assert LUHN_16 not in json.dumps(att)  # findings never carry the value


def test_grouped_luhn_number_found(work):
    inp, _ = work
    _plant(inp, "vendors", "address", "4111 1111 1111 1111")
    assert "luhn" in _checks(attest(inp))


def test_non_luhn_long_number_is_not_a_finding(work):
    inp, _ = work
    _plant(inp, "vendors", "address", NOT_LUHN_16)
    assert attest(inp)["passed"]


def test_fails_on_ssn(work):
    inp, _ = work
    _plant(inp, "employees", "address", f"SSN {SSN}")
    att = attest(inp)
    assert not att["passed"] and "ssn" in _checks(att)
    assert SSN not in json.dumps(att)


def test_tin_in_generator_format_is_not_an_ssn(work):
    inp, _ = work
    _plant(inp, "vendors", "tin", "12-3456789")
    assert attest(inp)["passed"]
    _plant(inp, "vendors", "tin", SSN)
    assert {"ssn", "tin"} <= _checks(attest(inp))


def test_fails_on_name_not_from_pools(work):
    inp, _ = work
    _plant(inp, "employees", "name", "Marcus Whitfield")  # invented; in neither pool
    att = attest(inp)
    assert not att["passed"] and _checks(att) == {"name"}


def test_name_check_is_exact_not_fuzzy(work):
    inp, _ = work
    _plant(inp, "employees", "name", "Alma Abbot")  # one letter short of a pool name
    assert "name" in _checks(attest(inp))
    _plant(inp, "employees", "name", "Alma Abbott")
    assert attest(inp)["passed"]
    _plant(inp, "vendors", "name", "Abbott Supply")  # missing the numeric suffix
    assert "name" in _checks(attest(inp))
    _plant(inp, "vendors", "name", "Abbott Supply 9")
    assert attest(inp)["passed"]


def test_fails_on_tampered_file(work):
    inp, _ = work
    _plant(inp, "vendors", "address", "9 Elm Rd", rehash=False)
    att = attest(inp)
    assert not att["passed"]
    assert any(f["check"] == "hash" and f["file"] == "vendors.csv" for f in att["findings"])


def test_fails_on_missing_manifest_or_unlisted_file(work):
    inp, _ = work
    (inp / "extra.csv").write_text("a\n1\n")
    assert any(f["detail"] == "not listed in the generator manifest"
               for f in attest(inp)["findings"])
    (inp / MANIFEST_FILE).unlink()
    assert not attest(inp)["passed"]


def test_fails_on_tampered_document_and_refused_action(work):
    inp, docs = work
    pdf = min(docs.glob("*.pdf"))
    pdf.write_bytes(pdf.read_bytes() + b"\n%/URI (http://example.test)\n")
    att = attest(inp, docs)
    assert {"hash", "intake"} <= _checks(att)


def test_cli_exit_codes_and_out_file(work, tmp_path):
    inp, docs = work
    out = tmp_path / "att.json"
    assert main([str(inp), "--docs", str(docs), "--out", str(out)]) == 0
    assert json.loads(out.read_text())["passed"] is True
    _plant(inp, "employees", "address", f"SSN {SSN}")
    assert main([str(inp), "--out", str(out)]) == 1
    assert json.loads(out.read_text())["passed"] is False


def test_attest_outputs_raises_and_leaves_failed_attestation(work):
    inp, _ = work
    _plant(inp, "employees", "address", f"SSN {SSN}")
    with pytest.raises(RuntimeError):
        attest_outputs(inp)
    assert json.loads((inp / "attestation.json").read_text())["passed"] is False


# --- the loader needs a passing attestation (R10) -----------------------------------------


@pytest.fixture
def loadable(work):
    inp, _ = work
    result = run_detection(load_inputs(inp))
    return inp, result.manifest


def _extracts(pool):
    with pool.connection() as conn:
        return conn.execute("SELECT * FROM data_extracts").fetchall()


def test_loader_records_attestation_hash(clean_db, loadable):
    inp, manifest = loadable
    sha = verify_attestation(inp)
    extract_id = load_inputs_to_db(clean_db, inp, manifest, **KW)
    (row,) = _extracts(clean_db)
    assert row["extract_id"] == extract_id and row["attestation_sha256"] == sha
    with clean_db.connection() as conn:
        detail = conn.execute("SELECT detail FROM audit_log WHERE action = 'data_extract_loaded'"
                              ).fetchone()["detail"]
    assert detail["attestation_sha256"] == sha


def test_loader_refuses_without_attestation(clean_db, loadable):
    inp, manifest = loadable
    (inp / "attestation.json").unlink()
    with pytest.raises(AttestationError, match="no synthetic-data attestation"):
        load_inputs_to_db(clean_db, inp, manifest, **KW)
    assert _extracts(clean_db) == []


def test_loader_refuses_failed_attestation(clean_db, loadable):
    inp, manifest = loadable
    att = json.loads((inp / "attestation.json").read_text())
    att["passed"] = False
    (inp / "attestation.json").write_text(json.dumps(att))
    with pytest.raises(AttestationError, match="did not pass"):
        load_inputs_to_db(clean_db, inp, manifest, **KW)
    assert _extracts(clean_db) == []


def test_loader_refuses_files_changed_after_attestation(clean_db, loadable):
    inp, manifest = loadable
    # control_totals.json is not part of the detection manifest, so only the attestation
    # notices a change to it (the totals still tie, as the content is the same data).
    path = inp / "control_totals.json"
    path.write_text(path.read_text() + "\n")
    with pytest.raises(AttestationError, match="control_totals.json does not match"):
        load_inputs_to_db(clean_db, inp, manifest, **KW)
    assert _extracts(clean_db) == []


def test_loader_refuses_attestation_missing_a_loaded_file(clean_db, loadable):
    inp, manifest = loadable
    att = json.loads((inp / "attestation.json").read_text())
    del att["file_sha256"]["vendors.csv"]
    (inp / "attestation.json").write_text(json.dumps(att))
    with pytest.raises(AttestationError, match="does not cover"):
        load_inputs_to_db(clean_db, inp, manifest, **KW)


def test_make_extract_can_supply_an_attestation_hash(clean_db):
    from tests.extracts import make_extract

    make_extract(clean_db, attestation_sha256="ab" * 32)
    assert _extracts(clean_db)[0]["attestation_sha256"] == "ab" * 32
