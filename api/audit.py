"""Tamper-evident, hash-chained audit log stored in Postgres.

Every case-API action is one row of ``audit_log`` with the fields::

    {"seq", "ts", "actor", "action", "target", "detail", "prev_hash", "hash"}

(plus an internal ``kind`` column used only to filter reads; it is never part of
the record or its hash, but it is derived from the hashed fields, and :meth:`AuditLog.verify`
checks that each row's stored ``kind`` matches, so relabeling a row is detected). ``hash = sha256(canonical_json(record without "hash"))``
and each record's ``prev_hash`` is the previous record's ``hash`` (``"0" * 64``
for the first). Editing, deleting, reordering or inserting a row anywhere
*before the last row* breaks the chain, which :meth:`AuditLog.verify` reports.

Appends are serialised by locking the single ``audit_head`` row
(``SELECT ... FOR UPDATE``), so ``seq`` is gap-free and unique across any number
of API workers. When a connection is bound (``db.tx.current_connection``) the
append joins the caller's transaction and commits with it, so a state change and
its audit record are atomic; otherwise it uses its own pooled connection and
commits.

``audit_head`` is the anchor for tail truncation: removing the newest rows leaves
a valid, shorter chain, but ``verify()`` also checks that the stored head
``(seq, hash)`` still matches the chain. Someone who can edit both tables can
still rewrite the head, so across restarts truncation is reliably detected only
against an external anchor passed as ``verify(expected_head=...)``. Production
publishes :meth:`AuditLog.head` (per record and periodically) and ships every
record to immutable (WORM / time-based-retention) Azure Blob storage, which is
the system of record: a hash chain shows tampering but cannot stop someone with
database write access from recomputing every hash.

``verify()`` keeps a constant-size cache (rows verified, last hash, bad index) and, when
the head moves, checks only the rows appended since (see its docstring for the staleness
bound).

Notes:
- ``detail`` values that are not JSON-native (``Decimal``, ``datetime`` ...)
  are stored via ``str()``; the returned record shows the stored form, which
  re-hashes to the stored hash.
- This module adds no PII itself; callers decide what goes into ``detail``.
  Keys that look like credentials are refused (see ``FORBIDDEN_DETAIL_KEYS``).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from psycopg.types.json import Jsonb

from common.settings import SettingMissing, audit_verify_seconds
from db.tx import current_connection

LOG = logging.getLogger(__name__)
GENESIS_HASH = "0" * 64
FORBIDDEN_DETAIL_KEYS = frozenset({"token", "authorization", "password", "secret"})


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


def _check_storable(value: Any) -> None:
    """Refuse values jsonb would reject (NUL) or normalise (floats), which breaks the chain."""
    if isinstance(value, float):
        raise ValueError("audit detail must not contain floats; use strings or integers")  # noqa: TRY004
    if isinstance(value, str):
        if "\x00" in value:
            raise ValueError("audit detail must not contain NUL characters")
    elif isinstance(value, dict):
        for key, inner in value.items():
            _check_storable(str(key))
            _check_storable(inner)
    elif isinstance(value, (list, tuple)):
        for inner in value:
            _check_storable(inner)


CHANGE_ACTIONS = frozenset(
    {
        "disposition",
        "assignment",
        "add_note",
        "referral",
        "dossier_run_requested",
        "dossier_run_succeeded",
        "dossier_run_failed",
        "model_kill_switch",
        "claim_verified",
        "workpaper_edited",
        "independence_recorded",
        "review_note_added",
        "review_note_resolved",
    }
)
_KINDS = frozenset({"all", "changes", "denied", "agent"})
_COLUMNS = "seq, ts, actor, action, target, detail, prev_hash, hash"


def audit_kind(actor: str, action: str, detail: dict) -> str:
    """Classify a record for filtered reads: agent, denied, changes or read."""
    outcome = detail.get("outcome")
    if actor.startswith("agent:"):
        return "agent"
    if outcome in (401, 403, 404):
        return "denied"
    if action in CHANGE_ACTIONS and outcome in (200, 202):
        return "changes"
    return "read"


class AuditLog:
    """Append-only, hash-chained audit log in the ``audit_log`` / ``audit_head`` tables."""

    def __init__(self, pool) -> None:
        self._pool = pool
        self._cache_lock = threading.Lock()
        # (head, (ok, first_bad_seq, rows_verified, last_verified_hash)): constant size
        self._cache: tuple[tuple[int, str], tuple[bool, int | None, int, str]] | None = None
        self._generation = 0  # incremented on every cache write (under _cache_lock)

    def _connection(self):
        """A context manager yielding the bound connection (no commit) or a pooled one."""
        bound = current_connection.get()
        if bound is not None:
            return _Borrowed(bound)
        return self._pool.connection()

    def append(self, actor: str, action: str, target: str, detail: dict) -> dict:
        _check_no_secrets(detail)
        _check_storable(detail)
        _check_storable(actor)
        _check_storable(action)
        _check_storable(target)
        # Normalise detail to its stored (JSON round-tripped) form.
        stored_detail = json.loads(canonical_json(detail))
        kind = audit_kind(actor, action, stored_detail)
        with self._connection() as conn:
            head = conn.execute("SELECT seq, hash FROM audit_head WHERE id = 1 FOR UPDATE").fetchone()
            record = {
                "seq": head["seq"] + 1,
                "ts": datetime.now(UTC).isoformat(),
                "actor": actor,
                "action": action,
                "target": target,
                "detail": stored_detail,
                "prev_hash": head["hash"],
            }
            record["hash"] = _record_hash(record)
            conn.execute(
                "INSERT INTO audit_log (seq, ts, actor, action, target, detail, prev_hash, hash, kind)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (record["seq"], record["ts"], actor, action, target, Jsonb(stored_detail),
                 record["prev_hash"], record["hash"], kind),
            )
            conn.execute(
                "UPDATE audit_head SET seq = %s, hash = %s WHERE id = 1",
                (record["seq"], record["hash"]),
            )
        return record

    def head(self) -> tuple[int, str]:
        """Return ``(last seq, last hash)``: the value to publish to an external (WORM) anchor."""
        with self._connection() as conn:
            row = conn.execute("SELECT seq, hash FROM audit_head WHERE id = 1").fetchone()
        return row["seq"], row["hash"]

    def read(self, limit: int = 50, before: int | None = None, kind: str = "all") -> list[dict]:
        """Records newest first; with ``before``, only those with ``seq < before``."""
        if not 1 <= limit <= 200:
            raise ValueError("limit must be between 1 and 200")
        if kind not in _KINDS:
            raise ValueError(f"kind must be one of {sorted(_KINDS)}")
        clauses, params = [], []
        if before is not None:
            clauses.append("seq < %s")
            params.append(before)
        if kind != "all":
            clauses.append("kind = %s")
            params.append(kind)
        where = f"WHERE {' AND '.join(clauses)} " if clauses else ""
        with self._connection() as conn:
            rows = conn.execute(
                f"SELECT {_COLUMNS} FROM audit_log {where}ORDER BY seq DESC LIMIT %s",
                (*params, limit),
            ).fetchall()
        return rows

    def _scan(
        self, start: int = 0, expected_prev: str = GENESIS_HASH, upto: int | None = None
    ) -> tuple[bool, int | None, int, str]:
        """Walk rows ``start + 1 .. upto`` (default: all): ``(ok, first_bad_seq, rows_verified, last_hash)``.

        With ``start > 0`` the first row must chain from ``expected_prev``, the hash of
        row ``start``. Only the running count and last hash are kept, so memory is constant.
        The ``kind`` column is outside the hash, so every row's stored ``kind`` must equal
        ``audit_kind(...)`` of its hashed fields; a relabeled row fails like a hash mismatch.
        """
        pos, last = start, expected_prev
        sql_upto = "" if upto is None else " AND seq <= %s"
        params = (start,) if upto is None else (start, upto)
        with self._pool.connection() as conn, conn.cursor(name="audit_verify") as cur:
            cur.execute(
                f"SELECT {_COLUMNS}, kind FROM audit_log WHERE seq > %s{sql_upto} ORDER BY seq",
                params,
            )
            for record in cur:
                pos += 1
                kind = record.pop("kind")  # outside the hash, so it is checked separately
                if (
                    record["seq"] != pos
                    or record["prev_hash"] != last
                    or record["hash"] != _record_hash(record)
                    or kind != audit_kind(record["actor"], record["action"], record["detail"])
                ):
                    return False, pos, pos - 1, last
                last = record["hash"]
        return True, None, pos, last

    def verify(
        self, expected_head: tuple[int, str] | None = None, *, force: bool = False
    ) -> tuple[bool, int | None]:
        """Return ``(True, None)`` if the chain is intact, else ``(False, first_bad_seq)``.

        ``first_bad_seq`` is the seq the first bad row should have had (its position).
        The stored ``audit_head`` and, if given, ``expected_head`` (an externally
        anchored ``head()``) must match the chain; otherwise ``(False, anchor_seq)``.

        The cache is constant-size: rows verified, the last verified hash and, when bad,
        the first bad index. A good result is extended incrementally when the head moves,
        so an edit to a row this process already verified is invisible to a non-forced
        call until the next forced scan. A *bad* result is sticky: a non-forced call
        returns it without rescanning, even after the head moves (a broken chain cannot
        heal by appending), so the request path never runs a full scan. Only
        ``force=True`` rescans the whole chain, without holding the cache lock, and may
        replace the cache (a bad result always wins; a good one replaces it only if there
        is no cache, or the cache is good and the new result covers at least as many
        rows, or the cache is bad and unchanged since the forced scan began, so a stale
        good scan never erases a newer bad result).

        The full scan runs outside the API processes: ``python -m db.verify_audit`` (or the
        agent worker, every ``AUDIT_FULL_VERIFY_SECONDS``) records the result in
        ``audit_verify_status``, and a non-forced call returns not-ok when that row says so.
        That bounds how long an edit can go unseen. The sticky failed status is reset only by
        an operator, after the chain is investigated and repaired or re-anchored:
        ``DELETE FROM audit_verify_status`` (the next scan writes a fresh row).
        Callers that report to a user should use :meth:`status`, which also treats a missing or
        stale status row as unverified outside ``APP_ENV=dev``.
        Scheduled integrity and anchor checks should use ``force=True``.
        """
        if not force:
            stored = self._stored_status()
            if stored is not None:
                return stored
        head = self.head()
        if force:
            with self._cache_lock:
                started = self._generation
            full = self._scan(upto=head[0])
            result = self._swap_forced(head, full, started)
        else:
            with self._cache_lock:
                if self._cache is None:
                    self._install(head, self._scan(upto=head[0]))
                elif self._cache[1][0] and self._cache[0] != head:
                    _, _, done, last = self._cache[1]
                    self._install(head, self._scan(done, last, upto=head[0]) if done else
                                  self._scan(upto=head[0]))
                result = self._cache[1]
        ok, bad, done, last = result
        if not ok:
            return False, bad
        for anchor in (head, expected_head):
            if anchor is None:
                continue
            seq, digest = anchor
            if seq <= 0:
                continue
            if seq > done:
                return False, seq
            if seq == done:
                stored = last
            else:  # earlier than the cached count: compare with the stored row's hash
                with self._pool.connection() as conn:
                    row = conn.execute("SELECT hash FROM audit_log WHERE seq = %s", (seq,)).fetchone()
                stored = row["hash"] if row else None
            if stored != digest:
                return False, seq
        return True, None

    def read_target(self, target: str, upto: int | None = None) -> list[dict]:
        """Every record whose target is ``target``, oldest first; with ``upto``, ``seq <= upto``."""
        with self._connection() as conn:
            rows = conn.execute(
                f"SELECT {_COLUMNS} FROM audit_log WHERE target = %s"
                " AND (%s::bigint IS NULL OR seq <= %s) ORDER BY seq",
                (target, upto, upto),
            ).fetchall()
        return rows

    def status(self) -> tuple[bool, str | None]:
        """``(verified, reason)`` for display. Outside ``APP_ENV=dev`` the chain counts as
        verified only if the out-of-process scan recorded an ok row within three scan intervals
        (``AUDIT_FULL_VERIFY_SECONDS``, required); no row, an older one, a missing setting or a
        row written with a different interval is unverified.
        In dev this is ``verify()``."""
        if os.environ.get("APP_ENV") == "dev":
            ok, bad = self.verify()
            return ok, None if ok else f"chain broken at seq {bad}"
        try:
            interval = audit_verify_seconds()
        except SettingMissing as exc:
            return False, str(exc)
        with self._connection() as conn:
            row = conn.execute(
                "SELECT ok, first_bad_seq, interval_seconds,"
                " checked_at < now() - %s * interval '1 second' AS stale"
                " FROM audit_verify_status WHERE id = 1",
                (3 * interval,),
            ).fetchone()
        if row is None:
            return False, "no full verification result has been recorded"
        if not row["ok"]:
            return False, f"chain broken at seq {row['first_bad_seq']}"
        if row["interval_seconds"] is not None and row["interval_seconds"] != interval:
            return False, "verifier interval differs from this process"
        if row["stale"]:
            return False, "the last full verification is out of date"
        ok, bad = self.verify()
        return ok, None if ok else f"chain broken at seq {bad}"

    def _stored_status(self) -> tuple[bool, int | None] | None:
        """``(False, first_bad_seq)`` if the out-of-process scan (``db.verify_audit``) recorded a
        broken chain, else ``None`` (no row counts as ok)."""
        with self._connection() as conn:
            row = conn.execute(
                "SELECT first_bad_seq FROM audit_verify_status WHERE id = 1 AND NOT ok"
            ).fetchone()
        return None if row is None else (False, row["first_bad_seq"])

    def rows_verified(self) -> int:
        """Rows covered by the cached scan result (0 if none yet)."""
        with self._cache_lock:
            return self._cache[1][2] if self._cache is not None else 0

    def _install(self, head, result) -> None:
        self._cache = (head, result)
        self._generation += 1

    def _swap_forced(self, head, full, started: int):
        """Install a forced full scan taken when the cache generation was ``started``."""
        with self._cache_lock:
            cached = self._cache[1] if self._cache is not None else None
            if (
                not full[0]
                or cached is None
                or (cached[0] and full[2] >= cached[2])
                or (not cached[0] and self._generation == started)
            ):
                self._install(head, full)
            return self._cache[1]

    def start_periodic_verify(
        self, interval: float, scan: Callable[[], tuple[bool, int | None]] | None = None
    ) -> Callable[[], None]:
        """Run ``scan`` (default ``verify(force=True)``; the worker passes
        ``db.verify_audit.run_full_verify``) every ``interval`` seconds (first run shortly
        after start) in a daemon thread; errors are logged and the loop continues. Returns a
        function that stops the thread and waits for it."""
        stop = threading.Event()

        def loop() -> None:
            wait = min(interval, 1.0)
            while not stop.wait(wait):
                wait = interval
                try:
                    ok, bad = (scan or (lambda: self.verify(force=True)))()
                    if not ok:
                        LOG.error("audit chain verification FAILED at seq %s", bad)
                except Exception:
                    LOG.exception("periodic audit verification failed; will retry")

        thread = threading.Thread(target=loop, name="audit-full-verify", daemon=True)
        thread.start()

        def stopper() -> None:
            stop.set()
            thread.join(timeout=30)

        return stopper


class _Borrowed:
    """Context manager lending a caller-owned connection without committing or closing it."""

    def __init__(self, conn) -> None:
        self._conn = conn

    def __enter__(self):
        return self._conn

    def __exit__(self, *exc) -> bool:
        return False
