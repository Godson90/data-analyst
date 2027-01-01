"""Out-of-process full audit-chain scan.

API workers never scan the whole chain (it roughly doubled read p95 at 300 users). One
process runs ``run_full_verify`` on a schedule and records the result in the single-row
``audit_verify_status`` table; ``AuditLog.verify()`` in the API reads that row, so a bad
result reaches every API worker. A bad result is sticky: a later good scan never flips
``ok`` back to true.

    python -m db.verify_audit --url URL [--every SECONDS]
"""

from __future__ import annotations

import argparse
import json
import logging
import signal
import threading

from api.audit import AuditLog
from common.settings import SettingMissing, audit_verify_seconds
from db.pool import make_pool

LOG = logging.getLogger(__name__)
EVENT_LOG = logging.getLogger("audit.verify")  # one JSON line per scan; alerts query it

# ok stays false once false; the first bad seq is kept; counters always refresh.
_UPSERT = """
INSERT INTO audit_verify_status (id, ok, first_bad_seq, rows_checked, head_seq, checked_at,
                                interval_seconds)
VALUES (1, %(ok)s, %(bad)s, %(rows)s, %(head)s, now(), %(interval)s)
ON CONFLICT (id) DO UPDATE SET
    ok = audit_verify_status.ok AND EXCLUDED.ok,
    first_bad_seq = CASE WHEN audit_verify_status.ok THEN EXCLUDED.first_bad_seq
                         ELSE audit_verify_status.first_bad_seq END,
    rows_checked = EXCLUDED.rows_checked,
    head_seq = EXCLUDED.head_seq,
    checked_at = EXCLUDED.checked_at,
    interval_seconds = EXCLUDED.interval_seconds
"""


def run_full_verify(
    pool, audit: AuditLog | None = None, interval: float | None = None
) -> tuple[bool, int | None]:
    """Scan the whole chain (``verify(force=True)``) and upsert the status row, recording
    ``interval`` (default: the shared ``AUDIT_FULL_VERIFY_SECONDS``, resolved before scanning)."""
    if interval is None:
        interval = audit_verify_seconds()
    audit = audit if audit is not None else AuditLog(pool)
    ok, bad = audit.verify(force=True)
    head_seq = audit.head()[0]
    with pool.connection() as conn:
        conn.execute(
            _UPSERT,
            {"ok": ok, "bad": bad, "rows": audit.rows_verified(), "head": head_seq,
             "interval": interval},
        )
    if not ok:
        LOG.error("audit chain verification FAILED at seq %s", bad)
    EVENT_LOG.info(json.dumps({
        "event": "audit_verify", "ok": ok, "bad_seq": bad, "head_seq": head_seq,
        "interval_seconds": int(interval),
    }))
    return ok, bad


def start_scan_loop(pool, interval: float):
    """Run ``run_full_verify`` every ``interval`` seconds in a daemon thread; returns a stop function."""
    audit = AuditLog(pool)
    return audit.start_periodic_verify(interval, scan=lambda: run_full_verify(pool, audit, interval))


def main() -> None:
    parser = argparse.ArgumentParser(description="Verify the audit hash chain and record the result.")
    parser.add_argument("--url", required=True)
    parser.add_argument("--every", type=float, default=None, help="loop every N seconds")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    try:
        interval = args.every if args.every is not None else audit_verify_seconds()
    except SettingMissing as exc:
        raise SystemExit(f"{exc}: set it or pass --every SECONDS") from exc
    if interval <= 0:
        raise SystemExit("--every must be greater than 0")
    pool = make_pool(args.url, min_size=1, max_size=2)
    try:
        if args.every is None:
            ok, bad = run_full_verify(pool, interval=interval)
            print("audit chain ok" if ok else f"audit chain BROKEN at seq {bad}")
            raise SystemExit(0 if ok else 1)
        stop = threading.Event()
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, lambda *_: stop.set())
        stop_scan = start_scan_loop(pool, interval)
        stop.wait()
        stop_scan()
    finally:
        pool.close()


if __name__ == "__main__":
    main()
