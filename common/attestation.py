"""Check a synthetic-data attestation before a loader records the data as an extract.

``python -m scripts.attest_synthetic`` writes ``attestation.json`` beside the generated inputs.
The loader calls :func:`verify_attestation`, which refuses unless the attestation says it
passed and every file it names still hashes to the recorded value.

Plan C hook: the pilot load path for real agency data does not use this module; it needs its own
approval record and is added there. Until then the loader has no way to record an extract
without a passing synthetic attestation.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

ATTESTATION_FILE = "attestation.json"
# The files a loader reads; each must be covered by the attestation.
REQUIRED_FILES = ("payments.csv", "vendors.csv", "employees.csv", "exclusions.csv",
                  "control_totals.json")


class AttestationError(Exception):
    """The synthetic-data attestation is missing, failed, or does not match the files."""


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_attestation(input_dir: Path) -> str:
    """SHA-256 of ``attestation.json`` when it passed and matches the files in ``input_dir``."""
    input_dir = Path(input_dir)
    path = input_dir / ATTESTATION_FILE
    if not path.is_file():
        raise AttestationError(
            f"no synthetic-data attestation: {ATTESTATION_FILE} is missing from {input_dir}; "
            "generate the data with python -m scripts.synth")
    try:
        att = json.loads(path.read_text())
    except ValueError as exc:
        raise AttestationError(f"{ATTESTATION_FILE} is not valid JSON") from exc
    if not isinstance(att, dict) or att.get("passed") is not True:
        raise AttestationError("the synthetic-data attestation did not pass")
    hashes = att.get("file_sha256")
    if not isinstance(hashes, dict):
        raise AttestationError("the attestation lists no file hashes")
    missing = [f for f in REQUIRED_FILES if f not in hashes]
    if missing:
        raise AttestationError(f"the attestation does not cover: {', '.join(missing)}")
    for name, want in hashes.items():
        f = input_dir / name
        if not f.is_file() or sha256_file(f) != want:
            raise AttestationError(f"{name} does not match the attestation")
    return sha256_file(path)


def verify_docs_attestation(docs_dir: Path) -> str:
    """SHA-256 of the ``attestation.json`` in ``docs_dir`` when it passed and covers exactly the
    files there: every file must be listed in ``docs_sha256`` with a matching hash, and no listed
    file may be missing. A missing, failed or partial attestation refuses (fails closed)."""
    docs_dir = Path(docs_dir)
    path = docs_dir / ATTESTATION_FILE
    if not path.is_file():
        raise AttestationError(
            f"no synthetic-data attestation for the documents: {ATTESTATION_FILE} is missing "
            f"from {docs_dir}; generate them with python -m scripts.synth --docs-out")
    try:
        att = json.loads(path.read_text())
    except ValueError as exc:
        raise AttestationError(f"{ATTESTATION_FILE} is not valid JSON") from exc
    if not isinstance(att, dict) or att.get("passed") is not True:
        raise AttestationError("the synthetic-data attestation did not pass")
    listed = att.get("docs_sha256")
    if not isinstance(listed, dict) or not listed:
        raise AttestationError("the attestation lists no document hashes")
    actual = {p.name for p in docs_dir.iterdir() if p.is_file() and p.name != ATTESTATION_FILE}
    for name in sorted(actual - listed.keys()):
        raise AttestationError(f"{name} is not covered by the attestation")
    for name in sorted(listed.keys() - actual):
        raise AttestationError(f"{name} is listed in the attestation but missing")
    for name, want in listed.items():
        if sha256_file(docs_dir / name) != want:
            raise AttestationError(f"{name} does not match the attestation")
    return sha256_file(path)
