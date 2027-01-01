import json
import subprocess
import sys
from decimal import Decimal

import pytest

from detection.models import Finding
from detection.rules import RULE_VERSIONS
from detection.run import RunResult, load_inputs, read_findings, run_detection, write_run
from scripts.synth import generate


@pytest.fixture(scope="module")
def synth_dir(tmp_path_factory):
    d = tmp_path_factory.mktemp("synth")
    for name, df in generate(7, 600).items():
        df.to_csv(d / f"{name}.csv", index=False)
    return d


@pytest.fixture(scope="module")
def data(synth_dir):
    return load_inputs(synth_dir)


def test_same_input_same_findings(data):
    a, b = run_detection(data), run_detection(data)
    assert [f.finding_id for f in a.findings] == [f.finding_id for f in b.findings]
    assert a.manifest["input_sha256"] == b.manifest["input_sha256"]
    assert a.manifest["run_id"] != b.manifest["run_id"]
    assert a.findings


def test_input_change_changes_hash(data):
    base = run_detection(data).manifest["input_sha256"]
    changed = {k: v.copy() for k, v in data.items()}
    changed["payments"].loc[changed["payments"].index[0], "amount"] += Decimal("1.00")
    new = run_detection(changed).manifest["input_sha256"]
    assert new["payments"] != base["payments"]
    assert new["vendors"] == base["vendors"]


def test_manifest_lists_every_rule_version(data):
    m = run_detection(data).manifest
    assert m["rule_versions"] == RULE_VERSIONS
    assert m["finding_count"] == len(run_detection(data).findings)
    assert m["code_version"]


def _f(rule, ev, amt, score):
    return Finding(rule, "1", "d", "e", (ev,), Decimal(amt), "reason", score)


def test_ranking_order(data):
    fs = [_f("A", "x1", "10.00", 0.5), _f("A", "x2", "99.00", 0.5), _f("A", "x3", "1.00", 0.9)]
    res = run_detection(data, rules={"A": lambda d: fs})
    assert [f.evidence_ids[0] for f in res.findings] == ["x3", "x2", "x1"]


def test_write_run_refuses_overwrite(data, tmp_path):
    res = run_detection(data)
    p = write_run(res, tmp_path)
    assert (p / "findings.parquet").exists() and (p / "manifest.json").exists()
    with pytest.raises(FileExistsError):
        write_run(res, tmp_path)


def test_write_read_roundtrip(data, tmp_path):
    res = run_detection(data)
    p = write_run(res, tmp_path)
    assert read_findings(p) == res.findings
    assert json.loads((p / "manifest.json").read_text())["run_id"] == res.manifest["run_id"]


def test_cli_end_to_end(synth_dir, tmp_path):
    r = subprocess.run(
        [sys.executable, "-m", "detection.run", "--input", str(synth_dir), "--out", str(tmp_path)],
        check=False, capture_output=True, text=True,
    )
    assert r.returncode == 0, r.stderr
    run_dir = next(tmp_path.iterdir())
    assert (run_dir / "findings.parquet").exists() and (run_dir / "manifest.json").exists()
    assert str(run_dir) in r.stdout


def test_cli_missing_input(tmp_path):
    r = subprocess.run(
        [sys.executable, "-m", "detection.run", "--input", str(tmp_path / "nope"),
         "--out", str(tmp_path)],
        check=False, capture_output=True, text=True,
    )
    assert r.returncode != 0
    assert "missing" in r.stderr.lower()


def test_runresult_type(data):
    assert isinstance(run_detection(data), RunResult)


def test_hostile_source_values_do_not_abort_run(data):
    import pandas as pd

    d = {k: v.copy() for k, v in data.items()}
    pay = d["payments"]
    base = pay.iloc[[0]].copy()
    extra = pd.concat([base, base], ignore_index=True)
    extra["payment_id"] = ["HOSTILE-1", "HOSTILE-2"]
    extra["invoice_no"] = "CRIME 7"
    extra["amount"] = Decimal("123.45")
    extra["pay_date"] = pd.Timestamp("2025-06-01")
    d["payments"] = pd.concat([pay, extra], ignore_index=True)
    vend = d["vendors"].copy()
    vid = vend["vendor_id"].iloc[0]
    vend.loc[vend.index[0], "name"] = "Fraud Kickback LLC"
    d["vendors"] = vend
    ex = d["exclusions"]
    row = ex.iloc[[0]].copy()
    row["name"] = "Fraud Kickback LLC"
    row["tin"] = None
    d["exclusions"] = pd.concat([ex, row], ignore_index=True)
    emp = d["employees"].copy()
    emp.loc[emp.index[0], "address"] = "Crime Street 1"
    emp.loc[emp.index[0], "bank_account"] = vend["bank_account"].iloc[0]
    d["employees"] = emp
    res = run_detection(d)
    assert res.findings
    assert any({"HOSTILE-1", "HOSTILE-2"} <= set(f.evidence_ids) for f in res.findings)
    assert any(f.rule_id == "EXCL_MATCH" and f.entity_key == vid for f in res.findings)
    for f in res.findings:
        low = f.reason.lower()
        assert "crime" not in low and "fraud" not in low and "kickback" not in low


def test_every_rule_sets_parameters_and_they_do_not_change_identity(data, tmp_path):
    result = run_detection(data)
    by_rule = {}
    for f in result.findings:
        by_rule.setdefault(f.rule_id, f)
        assert f.parameters["threshold_source"] == "configured default (synthetic)"
        assert f.parameters["threshold_version"] == "synthetic-default-1"
    assert set(by_rule) == {"DUP_PAY", "SPLIT_PO", "VEND_EMP", "EXCL_MATCH"}
    assert by_rule["SPLIT_PO"].parameters["threshold"] == "5000.00"
    assert by_rule["SPLIT_PO"].parameters["window_days"] == "7"
    assert by_rule["DUP_PAY"].parameters["window_days"] in {"90", "14"}
    assert by_rule["VEND_EMP"].parameters["fields_checked"] == "bank_account,address,phone"
    assert set(by_rule["VEND_EMP"].parameters["fields_matched"].split(",")) <= {
        "bank_account", "address", "phone"}
    assert by_rule["EXCL_MATCH"].parameters["match"] in {
        "TIN match", "name-only match, confirm identity"}
    assert by_rule["EXCL_MATCH"].parameters["payments_counted"] in {
        "on or after excluded_on", "all positive"}
    assert by_rule["DUP_PAY"].parameters["match"] in {
        "same invoice number", "similar invoice number (one edit)"}
    assert by_rule["SPLIT_PO"].parameters["min_parts"] == "2"
    f = by_rule["SPLIT_PO"]
    from dataclasses import replace
    assert replace(f, parameters={"x": "y"}).finding_id == f.finding_id
    run_dir = write_run(result, tmp_path / "runs")
    back = {x.finding_id: x for x in read_findings(run_dir)}
    assert all(back[x.finding_id].parameters == x.parameters for x in result.findings)


def test_code_version_prefers_app_git_sha(monkeypatch):
    from detection import run as run_mod

    sha = "0123456789abcdef0123456789abcdef01234567"
    monkeypatch.setenv("APP_GIT_SHA", sha)
    monkeypatch.setattr(
        run_mod.subprocess, "run", lambda *a, **k: pytest.fail("git must not be called")
    )
    assert run_mod._code_version() == sha


@pytest.mark.parametrize("bad", ["", "abc123", "G" * 40, "A" * 40, "a" * 41, "unknown"])
def test_code_version_ignores_malformed_app_git_sha(monkeypatch, bad):
    from detection import run as run_mod

    monkeypatch.setenv("APP_GIT_SHA", bad)
    seen = []

    class R:
        stdout = "f" * 40 + "\n"

    monkeypatch.setattr(run_mod.subprocess, "run", lambda *a, **k: seen.append(a) or R())
    assert run_mod._code_version() == "f" * 40
    assert seen
