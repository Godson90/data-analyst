"""Fail the IaC job on any Checkov finding or unexpected parsing error.

Usage: checkov_gate.py REPORT.json [--allow-parse-error PATH_SUFFIX ...]

Checkov exits 0 when it cannot parse a file, so a file can be skipped silently.
This gate reads the JSON report and fails when any check failed or any file
failed to parse, except files named with --allow-parse-error (known parser
limitations; each is still covered by the ARM scan of the compiled template).
"""
import json
import sys


def main(argv: list[str]) -> int:
    path = argv[1]
    allowed = [argv[i + 1] for i, a in enumerate(argv) if a == "--allow-parse-error"]
    with open(path) as fh:
        report = json.load(fh)
    reports = report if isinstance(report, list) else [report]
    bad = 0
    for rep in reports:
        summary = rep["summary"]
        print(f"{path}: {summary}")
        for chk in rep["results"]["failed_checks"]:
            print(f"FAILED {chk['check_id']} {chk['resource']} {chk['file_path']}")
            bad += 1
        for f in rep["results"].get("parsing_errors", []):
            if any(f.endswith(a) for a in allowed):
                print(f"allowed parse error: {f}")
            else:
                print(f"PARSE ERROR (file not scanned): {f}")
                bad += 1
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
