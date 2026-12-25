"""Tamper-evident, hash-chained audit log (append-only JSON Lines).

Every case-API action is appended here as one JSON object per line::

    {"seq", "ts", "actor", "action", "target", "detail", "prev_hash", "hash"}

``hash = sha256(canonical_json(record without "hash"))`` and each record's
``prev_hash`` is the previous record's ``hash`` (``"0" * 64`` for the first).
Editing, deleting, reordering or inserting a line anywhere *before the last
line* breaks the chain, which :meth:`AuditLog.verify` reports.

Removing lines from the *end* (tail truncation) leaves a valid, shorter chain.
The chain alone cannot show that. It is caught only by comparing with a known
head ``(seq, hash)``:
- within a process lifetime, the instance checks the file against its own
  in-memory head on every ``verify()``;
- across restarts, truncation is detectable ONLY against an external anchor,
  passed as ``verify(expected_head=...)``. A fresh instance without an anchor
  cannot detect it. Production publishes :meth:`AuditLog.head` to WORM storage
  (per line and periodically) and verifies against that anchor.

This local file is a stand-in: in production each line is also shipped to
immutable (WORM / time-based-retention) Azure Blob storage, which is the
system of record. A hash chain alone shows tampering; it cannot stop someone
who can rewrite the whole file from recomputing every hash, so WORM is required.

A crash mid-write can leave a partial last line. On open, a newline is added
after it so the next record stays on its own line. The partial line remains,
and ``verify()`` keeps reporting it.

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
        with self._lock:
            self._isolate_partial_tail()
            lines = self._read_lines()
            if lines:
                self._load_head(lines)

    def _isolate_partial_tail(self) -> None:
        """Terminate a partial last line (crash mid-write) so it can't absorb the next record."""
        if not self.path.exists() or self.path.stat().st_size == 0:
            return
        with open(self.path, "rb") as fh:
            fh.seek(-1, os.SEEK_END)
            ends_with_newline = fh.read(1) == b"\n"
        if not ends_with_newline:
            with open(self.path, "ab") as fh:
                fh.write(b"\n")
                fh.flush()
                os.fsync(fh.fileno())

    def _load_head(self, lines: list[str]) -> None:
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

    def head(self) -> tuple[int, str]:
        """Return ``(last seq, last hash)``: the value to publish to an external (WORM) anchor."""
        with self._lock:
            return self._seq, self._prev_hash

    def read(self, limit: int = 50, before: int | None = None) -> list[dict]:
        """Records newest first; with ``before``, only those with ``seq < before``."""
        if not 1 <= limit <= 200:
            raise ValueError("limit must be between 1 and 200")
        records: list[dict] = []
        for line in reversed(self._read_lines()):
            try:
                record = json.loads(line)
            except ValueError:
                continue  # garbled line: verify() reports it
            if not isinstance(record, dict) or type(record.get("seq")) is not int:
                continue
            if before is not None and record["seq"] >= before:
                continue
            records.append(record)
            if len(records) == limit:
                break
        return records

    def verify(self, expected_head: tuple[int, str] | None = None) -> tuple[bool, int | None]:
        """Return ``(True, None)`` if the chain is intact, else ``(False, first_bad_seq)``.

        ``first_bad_seq`` is the seq the first bad line should have had (its line number).
        Beyond the chain itself, the file must still contain this instance's own
        in-memory head (catches truncation during the process lifetime). If
        ``expected_head`` is given (an externally anchored ``head()``), the file
        must contain that record with exactly that hash; otherwise
        ``(False, expected_seq)``. Without an anchor, tail truncation that happened
        before this instance was created cannot be detected.
        """
        own_head = self.head()  # snapshot before reading: the file already holds it
        hashes: list[str] = []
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
            hashes.append(record["hash"])

        for anchor in (own_head, expected_head):
            if anchor is None:
                continue
            seq, digest = anchor
            if seq <= 0:
                continue
            if len(hashes) < seq or hashes[seq - 1] != digest:
                return False, seq
        return True, None
