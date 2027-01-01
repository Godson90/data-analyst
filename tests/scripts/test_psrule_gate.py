"""The PSRule zero-results guard (.github/scripts/psrule_gate.py) on hand-made result files."""

import json
import subprocess
import sys
from pathlib import Path

GATE = Path(__file__).resolve().parents[2] / ".github" / "scripts" / "psrule_gate.py"
KV = "Microsoft.KeyVault/vaults"


def _rec(rule="Azure.KeyVault.Logs", outcome="Pass", target="kv1", type_=KV):
    return {"ruleName": rule, "outcome": outcome, "targetName": target, "targetType": type_}


def _run(tmp_path, content, *extra):
    f = tmp_path / "r.json"
    f.write_text(content if isinstance(content, str) else json.dumps(content))
    return subprocess.run(
        [sys.executable, str(GATE), str(f), *extra], check=False, capture_output=True, text=True
    )


def test_passes_with_pass_and_fail_results(tmp_path):
    r = _run(tmp_path, [_rec(), _rec(outcome="Fail")], "--require-target-type", KV)
    assert r.returncode == 0, r.stdout


def test_fails_on_empty_results(tmp_path):
    assert _run(tmp_path, []).returncode == 1
    assert _run(tmp_path, "").returncode == 1


def test_fails_when_nothing_was_pass_or_fail(tmp_path):
    assert _run(tmp_path, [_rec(outcome="None")]).returncode == 1


def test_fails_when_required_type_missing(tmp_path):
    r = _run(tmp_path, [_rec()], "--require-target-type", "Microsoft.Storage/storageAccounts")
    assert r.returncode == 1 and "storageAccounts" in r.stdout


def test_fails_when_file_missing(tmp_path):
    r = subprocess.run(
        [sys.executable, str(GATE), str(tmp_path / "none.json")],
        check=False,
        capture_output=True,
        text=True,
    )
    assert r.returncode == 1
