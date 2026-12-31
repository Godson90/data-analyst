"""Reproducible detection run: execute rules over validated data, write findings + manifest."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pandas as pd

from detection.models import Finding
from detection.rules import RULE_VERSIONS, RULES, Rule
from detection.schemas import (
    EMPLOYEE_COLS,
    EXCLUSION_COLS,
    PAYMENT_COLS,
    VENDOR_COLS,
    validate_frame,
)

_INPUTS = (
    ("payments", PAYMENT_COLS, "payment_id"),
    ("vendors", VENDOR_COLS, "vendor_id"),
    ("employees", EMPLOYEE_COLS, "employee_id"),
    ("exclusions", EXCLUSION_COLS, None),
)


@dataclass
class RunResult:
    findings: list[Finding]
    manifest: dict


def hash_frame(df: pd.DataFrame) -> str:
    h = pd.util.hash_pandas_object(df, index=False).values.tobytes()
    return hashlib.sha256(h).hexdigest()


_FULL_SHA = re.compile(r"[0-9a-f]{40}")


def _code_version() -> str:
    # Container images have no .git: CI bakes the commit in as APP_GIT_SHA.
    baked = os.environ.get("APP_GIT_SHA", "")
    if _FULL_SHA.fullmatch(baked):
        return baked
    try:
        r = subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True,
            cwd=Path(__file__).resolve().parent,
        )
        return r.stdout.strip() or "unknown"
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def _rule_version(rule_id: str, findings: list[Finding]) -> str:
    if rule_id in RULE_VERSIONS:
        return RULE_VERSIONS[rule_id]
    # custom rule outside the registry: take the version it stamped on its findings
    seen = sorted({f.rule_version for f in findings if f.rule_id == rule_id})
    return ",".join(seen) if seen else "unknown"


def run_detection(data: dict[str, pd.DataFrame], rules: dict[str, Rule] | None = None) -> RunResult:
    """Run rules over validated frames. Inputs are hashed exactly as given."""
    rules = RULES if rules is None else rules
    started = datetime.now(UTC).isoformat()
    findings: list[Finding] = []
    for rule_id in sorted(rules):
        findings.extend(rules[rule_id](data))
    findings.sort(key=lambda f: (-f.score, -f.amount_at_risk, f.finding_id))
    manifest = {
        "run_id": str(uuid.uuid4()),
        "started_at": started,
        "rule_versions": {r: _rule_version(r, findings) for r in sorted(rules)},
        "input_sha256": {k: hash_frame(v) for k, v in sorted(data.items())},
        "finding_count": len(findings),
        "code_version": _code_version(),
    }
    return RunResult(findings=findings, manifest=manifest)


def write_run(result: RunResult, out_dir: Path) -> Path:
    run_dir = Path(out_dir) / result.manifest["run_id"]
    if run_dir.exists():
        raise FileExistsError(f"run directory already exists: {run_dir}")
    run_dir.mkdir(parents=True)
    rows = [
        {
            "finding_id": f.finding_id,
            "rule_id": f.rule_id,
            "rule_version": f.rule_version,
            "domain": f.domain,
            "entity_key": f.entity_key,
            "evidence_ids": list(f.evidence_ids),
            "amount_at_risk": str(f.amount_at_risk),
            "reason": f.reason,
            "score": f.score,
            "parameters": json.dumps(dict(f.parameters), sort_keys=True),
        }
        for f in result.findings
    ]
    cols = ["finding_id", "rule_id", "rule_version", "domain", "entity_key",
            "evidence_ids", "amount_at_risk", "reason", "score", "parameters"]
    pd.DataFrame(rows, columns=cols).to_parquet(run_dir / "findings.parquet", index=False)
    (run_dir / "manifest.json").write_text(
        json.dumps(result.manifest, sort_keys=True, indent=2) + "\n"
    )
    return run_dir


def read_findings(run_dir: Path) -> list[Finding]:
    df = pd.read_parquet(Path(run_dir) / "findings.parquet")
    return [
        Finding(
            rule_id=r.rule_id,
            rule_version=r.rule_version,
            domain=r.domain,
            entity_key=r.entity_key,
            evidence_ids=tuple(r.evidence_ids),
            amount_at_risk=Decimal(r.amount_at_risk),
            reason=r.reason,
            score=float(r.score),
            parameters=json.loads(getattr(r, "parameters", None) or "{}"),
        )
        for r in df.itertuples(index=False)
    ]


def load_inputs(input_dir: Path) -> dict[str, pd.DataFrame]:
    input_dir = Path(input_dir)
    missing = [f"{n}.csv" for n, _, _ in _INPUTS if not (input_dir / f"{n}.csv").is_file()]
    if missing:
        raise FileNotFoundError(f"missing input files in {input_dir}: {', '.join(missing)}")
    return {
        name: validate_frame(
            pd.read_csv(input_dir / f"{name}.csv", dtype=str, keep_default_na=True), cols, key
        )
        for name, cols, key in _INPUTS
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Run all detection rules and write a run directory.")
    ap.add_argument("--input", default="data/synth")
    ap.add_argument("--out", default="out/runs")
    args = ap.parse_args(argv)
    try:
        data = load_inputs(Path(args.input))
    except FileNotFoundError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    result = run_detection(data)
    run_dir = write_run(result, Path(args.out))
    print(f"run directory: {run_dir}")
    print(f"findings: {len(result.findings)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
