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
