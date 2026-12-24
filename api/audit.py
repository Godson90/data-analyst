"""Tamper-evident, hash-chained audit log (append-only JSON Lines).

Every case-API action is appended here as one JSON object per line::

    {"seq", "ts", "actor", "action", "target", "detail", "prev_hash", "hash"}

``hash = sha256(canonical_json(record without "hash"))`` and each record's
``prev_hash`` is the previous record's ``hash`` (``"0" * 64`` for the first).
Editing, deleting, reordering or inserting a line therefore breaks the chain,
which :meth:`AuditLog.verify` reports.

This local file is a stand-in: in production each line is also shipped to
immutable (WORM / time-based-retention) Azure Blob storage, which is the
system of record. A hash chain alone shows tampering; it cannot stop someone
who can rewrite the whole file from recomputing every hash, so WORM is required.

Notes:
- ``detail`` values that are not JSON-native (``Decimal``, ``datetime`` ...)
  are stored via ``str()``; the returned record shows the stored form.
- This module adds no PII itself; callers decide what goes into ``detail``.
  Keys that look like credentials are refused (see ``FORBIDDEN_DETAIL_KEYS``).
- One ``AuditLog`` instance must be the only writer of a file (the lock is
  per instance / per process).
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

GENESIS_HASH = "0" * 64
FORBIDDEN_DETAIL_KEYS = frozenset({"token", "authorization", "password", "secret"})
_FIELDS = ("seq", "ts", "actor", "action", "target", "detail", "prev_hash", "hash")


def canonical_json(obj: Any) -> bytes:
    """Deterministic UTF-8 JSON used for hashing; non-JSON-native values go through str()."""
    return json.dumps(
        obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str
    ).encode("utf-8")


def _record_hash(record: dict) -> str:
    body = {k: v for k, v in record.items() if k != "hash"}
    return hashlib.sha256(canonical_json(body)).hexdigest()


def _check_no_secrets(value: Any) -> None:
    if isinstance(value, dict):
        for key, inner in value.items():
            if str(key).lower() in FORBIDDEN_DETAIL_KEYS:
                raise ValueError(f"audit detail must not contain credential key {key!r}")
            _check_no_secrets(inner)
    elif isinstance(value, (list, tuple)):
        for inner in value:
            _check_no_secrets(inner)


class AuditLog:
    """Append-only, hash-chained audit log stored as JSON Lines at ``path``."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()
        self._seq = 0
        self._prev_hash = GENESIS_HASH
        self._resume()

    def _read_lines(self) -> list[str]:
        if not self.path.exists():
            return []
        with open(self.path, encoding="utf-8", newline="") as fh:
            text = fh.read()
        # Split on "\n" only: canonical JSON may legally contain U+2028 etc.,
        # which str.splitlines() would treat as line breaks.
        lines = text.split("\n")
        if lines and lines[-1] == "":
            lines.pop()
        return lines

    def _resume(self) -> None:
        """Continue the chain from the last line. A broken chain is never healed."""
        lines = self._read_lines()
        if not lines:
            return
        try:
            last = json.loads(lines[-1])
            self._seq = int(last["seq"])
            self._prev_hash = str(last["hash"])
        except (ValueError, KeyError, TypeError):
            # Garbled tail: keep appending after it; verify() keeps reporting the break.
            self._seq = len(lines)
            self._prev_hash = hashlib.sha256(lines[-1].encode("utf-8")).hexdigest()

    def append(self, actor: str, action: str, target: str, detail: dict) -> dict:
        _check_no_secrets(detail)
        # Normalise detail to its stored (JSON round-tripped) form.
        stored_detail = json.loads(canonical_json(detail))
        with self._lock:
            record = {
                "seq": self._seq + 1,
                "ts": datetime.now(UTC).isoformat(),
                "actor": actor,
                "action": action,
                "target": target,
                "detail": stored_detail,
                "prev_hash": self._prev_hash,
            }
            record["hash"] = _record_hash(record)
            line = canonical_json(record).decode("utf-8")
            with open(self.path, "a", encoding="utf-8", newline="") as fh:
                fh.write(line + "\n")
                fh.flush()
                os.fsync(fh.fileno())
            self._seq = record["seq"]
            self._prev_hash = record["hash"]
        return record

    def verify(self) -> tuple[bool, int | None]:
        """Return ``(True, None)`` if the chain is intact, else ``(False, first_bad_seq)``.

        ``first_bad_seq`` is the seq the first bad line should have had (its line number).
        """
        expected_prev = GENESIS_HASH
        for lineno, line in enumerate(self._read_lines(), start=1):
            try:
                record = json.loads(line)
            except ValueError:
                return False, lineno
            if (
                not isinstance(record, dict)
                or set(record) != set(_FIELDS)
                or type(record["seq"]) is not int
                or record["seq"] != lineno
                or record["prev_hash"] != expected_prev
                or record["hash"] != _record_hash(record)
            ):
                return False, lineno
            expected_prev = record["hash"]
        return True, None
