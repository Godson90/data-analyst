"""Fail the infra job when PSRule evaluated nothing (a green run that checked no resources).

Usage: psrule_gate.py RESULTS.json [--require-target-type TYPE ...]

PSRule for Azure exits 0 when expansion yields no objects (for example a Bicep file whose required
parameters have no values). This reads the JSON results written by the ps-rule action
(outputFormat: Json) and fails when no rule produced a Pass or Fail result, or when a required
Azure resource type was never evaluated. Rule failures themselves already fail the action.
Key names are matched case-insensitively.
"""
import argparse
import json
import sys


def _get(rec: dict, name: str):
    for k, v in rec.items():
        if k.lower() == name:
            return v
    return None


def check(records: list, required_types: list[str]) -> list[str]:
    """Return the problems found (empty list means the gate passes)."""
    processed = [r for r in records if str(_get(r, "outcome")).lower() in {"pass", "fail"}]
    if not processed:
        return ["PSRule processed zero objects: no rule returned a Pass or Fail result"]
    problems = []
    if not {str(_get(r, "rulename")) for r in processed} - {"None"}:
        problems.append("PSRule ran zero rules")
    seen = {str(_get(r, "targettype")).lower() for r in processed}
    for t in required_types:
        if t.lower() not in seen:
            problems.append(f"no results for required resource type {t} (expansion incomplete)")
    return problems


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("results")
    ap.add_argument("--require-target-type", action="append", default=[])
    args = ap.parse_args(argv[1:])
    try:
        with open(args.results) as fh:
            text = fh.read()
    except OSError as e:
        print(f"PSRule results file unreadable: {e}")
        return 1
    data = json.loads(text) if text.strip() else []
    records = data if isinstance(data, list) else [data]
    problems = check(records, args.require_target_type)
    rules = {_get(r, "rulename") for r in records}
    targets = {_get(r, "targetname") for r in records}
    print(f"{args.results}: {len(records)} results, {len(rules)} rules, {len(targets)} targets")
    for p in problems:
        print(f"GATE FAIL: {p}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
