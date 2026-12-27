"""Read-only, case-scoped payment ledger tools.

Pure functions ``(pool, scope, **args) -> dict``; the MCP wrapper in ``common`` only verifies
the run token, loads the scope and calls these. Run: ``python -m mcp_servers.ledger --port N``.
"""

from __future__ import annotations

from datetime import date, timedelta

from detection.models import money
from mcp_servers.scope import Scope, parse_date

MAX_RECORDS = 50
WINDOW_PAD_DAYS = 180
MAX_WINDOW_DAYS = 366
DEFAULT_PORT = 8711

NOT_FOUND = {"error": "not_found", "detail": "No such record in this case's records"}

_COLS = (
    "payment_id, vendor_id, invoice_no, invoice_date, pay_date, amount, agency, po_id,"
    " cardholder_id"
)


def not_found() -> dict:
    return dict(NOT_FOUND)


def invalid(detail: str) -> dict:
    return {"error": "invalid_argument", "detail": detail}


def _date(v: object) -> str | None:
    d = None if v is None else parse_date(v)
    return None if d is None else d.isoformat()


def payment_record(r: dict) -> dict:
    """Same fields and rendering as ``EvidenceIndex.evidence()`` payments, plus the vendor id."""
    amount = r["amount"]
    return {
        "source_type": "payment",
        "source_id": f"payment:{r['payment_id']}",
        "payment_id": r["payment_id"],
        "vendor_id": r["vendor_id"],
        "pay_date": _date(r["pay_date"]),
        "invoice_no": r["invoice_no"],
        "invoice_date": _date(r["invoice_date"]),
        "amount": None if amount is None else str(money(amount)),
        "agency": r["agency"],
        "po_id": r["po_id"],
        "cardholder_id": r["cardholder_id"],
    }


def _listing(rows: list[dict], source_id: str, **extra) -> dict:
    """A query result that is itself a citable record: claims about how many payments a query
    returned, or over which window, cite it (the single payment records hold neither)."""
    records = [payment_record(r) for r in rows[:MAX_RECORDS]]
    return {
        "source_type": "payment",
        "source_id": source_id,
        "payment_ids": [r["payment_id"] for r in records],
        "records": records,
        "total": len(rows),
        "truncated": len(rows) > MAX_RECORDS,
        **extra,
    }


def get_payment(pool, scope: Scope, *, payment_id: str) -> dict:
    with pool.connection() as conn:
        row = conn.execute(
            f"SELECT {_COLS} FROM src_payments WHERE payment_id = %s", (payment_id,)
        ).fetchone()
    if row is None or not (
        row["payment_id"] in scope.payment_ids or row["vendor_id"] in scope.vendor_ids
    ):
        return not_found()
    return payment_record(row)


def _window(scope: Scope, start: str | None, end: str | None) -> tuple[date, date] | dict:
    s = e = None
    if start is not None:
        s = parse_date(start) if len(start) == 10 else None
        if s is None:
            return invalid("start must be an ISO date YYYY-MM-DD")
    if end is not None:
        e = parse_date(end) if len(end) == 10 else None
        if e is None:
            return invalid("end must be an ISO date YYYY-MM-DD")
    first, last = scope.first_pay_date, scope.last_pay_date
    if s is None and e is None and first is not None and last is not None:
        # +-180 days around the case payments, shrunk evenly so the window stays within the cap
        pad = min(WINDOW_PAD_DAYS, max(0, (MAX_WINDOW_DAYS - (last - first).days) // 2))
        s, e = first - timedelta(days=pad), last + timedelta(days=pad)
    if s is not None and e is None and last is not None:
        e = last + timedelta(days=WINDOW_PAD_DAYS)
    if e is not None and s is None and first is not None:
        s = first - timedelta(days=WINDOW_PAD_DAYS)
    if s is None and e is None:
        return invalid("start or end is required for this case")
    if s is None:
        s = e - timedelta(days=MAX_WINDOW_DAYS)
    if e is None:
        e = s + timedelta(days=MAX_WINDOW_DAYS)
    if e < s:
        return invalid("end must not be before start")
    return s, min(e, s + timedelta(days=MAX_WINDOW_DAYS))


def vendor_payments(
    pool, scope: Scope, *, vendor_id: str, start: str | None = None, end: str | None = None
) -> dict:
    if vendor_id not in scope.vendor_ids:
        return not_found()
    win = _window(scope, start, end)
    if isinstance(win, dict):
        return win
    s, e = win
    with pool.connection() as conn:
        rows = conn.execute(
            f"SELECT {_COLS} FROM src_payments WHERE vendor_id = %s"
            " AND pay_date >= %s AND pay_date <= %s ORDER BY pay_date, payment_id",
            (vendor_id, s.isoformat(), e.isoformat()),
        ).fetchall()
    return _listing(rows, f"vendor_payments:{vendor_id}",
                    window={"start": s.isoformat(), "end": e.isoformat()})


def payments_by_invoice(pool, scope: Scope, *, invoice_no: str) -> dict:
    with pool.connection() as conn:
        rows = conn.execute(
            f"SELECT {_COLS} FROM src_payments WHERE invoice_no = %s AND vendor_id = ANY(%s)"
            " ORDER BY pay_date, payment_id",
            (invoice_no, sorted(scope.vendor_ids)),
        ).fetchall()
    return _listing(rows, f"payments_by_invoice:{invoice_no}")


TOOLS = {
    "get_payment": get_payment,
    "vendor_payments": vendor_payments,
    "payments_by_invoice": payments_by_invoice,
}


if __name__ == "__main__":
    from mcp_servers.common import run_main

    run_main("ledger", TOOLS, DEFAULT_PORT)
