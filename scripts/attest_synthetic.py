"""Attest that a generated dataset is synthetic before any loader records it (S3).

``python -m scripts.attest_synthetic <input_dir> [--docs <docs_dir>] --out attestation.json``
exits non-zero on any finding and always writes the attestation (with ``"passed": false`` and
the findings). A finding names the check, file, row and column, never the matched value.

Checks:
- an SSN-shaped value (``ddd-dd-dddd``) anywhere, and any TIN that is not the generator's
  ``dd-ddddddd`` format;
- any 13-19 digit run (also in 4-digit groups) that passes the Luhn check;
- an employee name not exactly ``<FIRST> <LAST>``, a vendor name not exactly
  ``<LAST> <BIZ> <n>``, an exclusion name not exactly ``Barred <LAST> <n>`` or a vendor name
  (all from the generator's pools, compared exactly);
- any file whose hash differs from ``generator_manifest.json``, a manifest file that is missing,
  or a data file the manifest does not list;
- with ``--docs``: the same hash check, the same SSN and Luhn scan over the PDF text, and the
  document intake rules (no refused PDF actions).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import pandas as pd
from pypdf import PdfReader

from common.attestation import ATTESTATION_FILE, sha256_file
from db.documents import pdf_refusal
from scripts.synth import BIZ, FIRST, LAST, MANIFEST_FILE

SSN = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
TIN = re.compile(r"^\d{2}-\d{7}$")
_RUN = re.compile(r"(?<!\d)\d{13,19}(?!\d)")
_GROUPED = re.compile(r"(?<!\d)\d{4}([ -])\d{4}\1\d{4}\1\d{1,7}(?!\d)")
_FIRST, _LAST, _BIZ = set(FIRST), set(LAST), set(BIZ)


def luhn(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def _scan_text(text: str) -> list[str]:
    """Which of ``ssn`` / ``luhn`` the text trips."""
    out = []
    if SSN.search(text):
        out.append("ssn")
    runs = [m.group() for m in _RUN.finditer(text)]
    runs += [re.sub(r"\D", "", m.group()) for m in _GROUPED.finditer(text)]
    if any(13 <= len(r) <= 19 and luhn(r) for r in runs):
        out.append("luhn")
    return out


def _person(name: str) -> bool:
    parts = name.split(" ")
    return len(parts) == 2 and parts[0] in _FIRST and parts[1] in _LAST


def _vendor(name: str) -> bool:
    parts = name.split(" ")
    return (len(parts) == 3 and parts[0] in _LAST and parts[1] in _BIZ
            and parts[2].isdigit())


def _barred(name: str, vendor_names: set[str]) -> bool:
    parts = name.split(" ")
    if len(parts) == 3 and parts[0] == "Barred" and parts[1] in _LAST and parts[2].isdigit():
        return True
    return name in vendor_names


def _files(d: Path) -> list[Path]:
    skip = {MANIFEST_FILE, ATTESTATION_FILE}
    return sorted(p for p in d.iterdir() if p.is_file() and p.name not in skip)


def _check_hashes(d: Path, label: str, findings: list[dict]) -> tuple[dict, dict]:
    """Compare every file to the generator manifest; returns (manifest, file hashes)."""
    mpath = d / MANIFEST_FILE
    if not mpath.is_file():
        findings.append({"check": "hash", "file": f"{label}{MANIFEST_FILE}",
                         "detail": "generator manifest is missing"})
        return {}, {}
    manifest = json.loads(mpath.read_text())
    listed = manifest.get("file_sha256", {})
    actual = {p.name: sha256_file(p) for p in _files(d)}
    for name, want in listed.items():
        if name not in actual:
            findings.append({"check": "hash", "file": f"{label}{name}", "detail": "missing"})
        elif actual[name] != want:
            findings.append({"check": "hash", "file": f"{label}{name}",
                             "detail": "does not match the generator manifest"})
    for name in actual.keys() - listed.keys():
        findings.append({"check": "hash", "file": f"{label}{name}",
                         "detail": "not listed in the generator manifest"})
    return manifest, {**actual, MANIFEST_FILE: sha256_file(mpath)}


def _check_csvs(d: Path, findings: list[dict], counts: dict) -> None:
    frames = {p.stem: pd.read_csv(p, dtype=str, keep_default_na=False) for p in d.glob("*.csv")}
    for stem, df in frames.items():
        counts[stem] = len(df)
        for col in df.columns:
            for i, val in enumerate(df[col]):
                for kind in _scan_text(val):
                    findings.append({"check": kind, "file": f"{stem}.csv", "row": i,
                                     "column": col})
    vendors = frames.get("vendors")
    vendor_names = set(vendors["name"]) if vendors is not None else set()

    def names(stem: str, ok) -> None:
        df = frames.get(stem)
        if df is None or "name" not in df:
            return
        for i, v in enumerate(df["name"]):
            if not ok(v):
                findings.append({"check": "name", "file": f"{stem}.csv", "row": i,
                                 "column": "name"})

    names("employees", _person)
    names("vendors", _vendor)
    names("exclusions", lambda v: _barred(v, vendor_names))
    for stem in ("vendors", "exclusions"):
        df = frames.get(stem)
        if df is not None and "tin" in df:
            for i, v in enumerate(df["tin"]):
                if v and not TIN.match(v):
                    findings.append({"check": "tin", "file": f"{stem}.csv", "row": i,
                                     "column": "tin"})


def _check_docs(d: Path, findings: list[dict], counts: dict) -> None:
    pdfs = sorted(d.glob("*.pdf"))
    counts["documents"] = len(pdfs)
    for p in pdfs:
        why = pdf_refusal(p.read_bytes())
        if why:
            findings.append({"check": "intake", "file": f"docs/{p.name}", "detail": why})
            continue
        try:
            text = "\n".join(pg.extract_text() or "" for pg in PdfReader(p).pages)
        except Exception:  # noqa: BLE001 - unreadable means uninspectable: fail closed
            findings.append({"check": "intake", "file": f"docs/{p.name}",
                             "detail": "text cannot be extracted"})
            continue
        for kind in _scan_text(text):
            findings.append({"check": kind, "file": f"docs/{p.name}"})


def attest(input_dir: Path, docs_dir: Path | None = None) -> dict:
    """Run every check and return the attestation (``passed`` is False when any finding)."""
    input_dir = Path(input_dir)
    findings: list[dict] = []
    counts: dict[str, int] = {}
    manifest, hashes = _check_hashes(input_dir, "", findings)
    _check_csvs(input_dir, findings, counts)
    att: dict = {"passed": False, "counts": counts, "file_sha256": hashes,
                 "generator_manifest": manifest}
    if docs_dir is not None:
        docs_dir = Path(docs_dir)
        dmanifest, dhashes = _check_hashes(docs_dir, "docs/", findings)
        _check_docs(docs_dir, findings, counts)
        att["docs_sha256"] = dhashes
        att["docs_generator_manifest"] = dmanifest
    att["findings"] = findings
    att["passed"] = not findings
    return att


def write_attestation(att: dict, out: Path) -> None:
    Path(out).write_text(json.dumps(att, sort_keys=True, indent=2) + "\n")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("input_dir", type=Path)
    ap.add_argument("--docs", type=Path, default=None)
    ap.add_argument("--out", type=Path, default=None,
                    help="default: attestation.json inside input_dir (where loaders look)")
    args = ap.parse_args(argv)
    att = attest(args.input_dir, args.docs)
    write_attestation(att, args.out or args.input_dir / ATTESTATION_FILE)
    if att["passed"]:
        print(f"attestation passed: {att['counts']}")
        return 0
    for f in att["findings"][:20]:
        print("finding:", json.dumps(f), file=sys.stderr)
    print(f"attestation FAILED: {len(att['findings'])} finding(s)", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
