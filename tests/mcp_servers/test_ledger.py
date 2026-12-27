from __future__ import annotations

from datetime import date, timedelta

from mcp_servers import ledger

NOT_FOUND = {"error": "not_found", "detail": "No such record in this case's records"}


def _insert_payments(pool, vendor_id, n, pay_date="2024-03-01"):
    with pool.connection() as conn:
        for i in range(n):
            conn.execute(
                "INSERT INTO src_payments (row_no, payment_id, vendor_id, invoice_no, invoice_date,"
                " pay_date, amount, agency) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                (900000 + i, f"PX{i:05d}", vendor_id, "INV-X", pay_date, pay_date, "10.5", "A1"),
            )


def test_get_payment_in_scope_and_rendering(world):
    f = world.dup_case()
    s = world.scope(f)
    pid = min(s.payment_ids)
    rec = ledger.get_payment(world.pool, s, payment_id=pid)
    assert rec["source_type"] == "payment" and rec["source_id"] == f"payment:{pid}"
    ev = next(p for p in _evidence(world, f) if p["payment_id"] == pid)
    for k, v in ev.items():
        assert rec[k] == v, k
    assert isinstance(rec["amount"], str)


def _evidence(world, f):
    from api.evidence import EvidenceIndex

    return EvidenceIndex.from_db(world.pool).evidence(f)["payments"]


def test_out_of_scope_ids_rejected_and_audited(world):
    f = world.dup_case()
    s = world.scope(f)
    other = world.scope(world.other_case(f))
    foreign_pid = min(other.payment_ids)
    foreign_vendor = min(other.vendor_ids)
    assert ledger.get_payment(world.pool, s, payment_id=foreign_pid) == NOT_FOUND
    assert ledger.get_payment(world.pool, s, payment_id="P-nope") == NOT_FOUND
    assert ledger.vendor_payments(world.pool, s, vendor_id=foreign_vendor) == NOT_FOUND
    with world.pool.connection() as conn:
        inv = conn.execute(
            "SELECT invoice_no FROM src_payments WHERE payment_id = %s", (foreign_pid,)
        ).fetchone()["invoice_no"]
    res = ledger.payments_by_invoice(world.pool, s, invoice_no=inv)
    assert all(r["vendor_id"] in s.vendor_ids for r in res["records"])
    assert foreign_pid not in {r["payment_id"] for r in res["records"]}


def test_vendor_payments_window_capped(world):
    f = world.dup_case()
    s = world.scope(f)
    v = min(s.vendor_ids)
    res = ledger.vendor_payments(world.pool, s, vendor_id=v)
    ws, we = (date.fromisoformat(res["window"][k]) for k in ("start", "end"))
    assert ws <= s.first_pay_date <= s.last_pay_date <= we
    assert (we - ws).days <= 366
    assert (s.first_pay_date - ws).days <= 180 and (we - s.last_pay_date).days <= 180
    assert {r["payment_id"] for r in res["records"]} >= set(s.payment_ids)
    wide = ledger.vendor_payments(
        world.pool, s, vendor_id=v, start="2000-01-01", end="2099-12-31"
    )
    assert date.fromisoformat(wide["window"]["end"]) - date.fromisoformat(
        wide["window"]["start"]
    ) == timedelta(days=366)
    for r in wide["records"]:
        assert wide["window"]["start"] <= r["pay_date"] <= wide["window"]["end"]


def test_vendor_payments_bad_dates(world):
    s = world.scope(world.dup_case())
    v = min(s.vendor_ids)
    for kw in ({"start": "01/02/2024"}, {"end": "nope"}, {"start": "2024-13-40"},
               {"start": "2024-05-01", "end": "2024-01-01"}):
        res = ledger.vendor_payments(world.pool, s, vendor_id=v, **kw)
        assert res["error"] == "invalid_argument"


def test_results_capped_at_50(world):
    s = world.scope(world.dup_case())
    v = min(s.vendor_ids)
    _insert_payments(world.pool, v, 60, pay_date=s.first_pay_date.isoformat())
    res = ledger.vendor_payments(world.pool, s, vendor_id=v)
    assert len(res["records"]) == 50 and res["truncated"] and res["total"] >= 60
    by_inv = ledger.payments_by_invoice(world.pool, s, invoice_no="INV-X")
    assert len(by_inv["records"]) == 50 and by_inv["total"] == 60 and by_inv["truncated"]
    assert all(r["source_type"] == "payment" and r["source_id"] for r in res["records"])


def test_payment_listings_are_citable_records_with_window_and_total(world):
    # Live eval 2026-12-27: claims about a query's window or count cited single payment records,
    # which hold neither; the listing itself must be a record the claim can cite.
    f = world.dup_case()
    s = world.scope(f)
    v = min(s.vendor_ids)
    res = ledger.vendor_payments(world.pool, s, vendor_id=v)
    assert res["source_type"] == "payment" and res["source_id"] == f"vendor_payments:{v}"
    assert res["total"] == len(res["records"]) and res["window"]["start"]
    assert res["payment_ids"] == [r["payment_id"] for r in res["records"]]
    inv = ledger.get_payment(world.pool, s, payment_id=min(s.payment_ids))["invoice_no"]
    byinv = ledger.payments_by_invoice(world.pool, s, invoice_no=inv)
    assert byinv["source_type"] == "payment"
    assert byinv["source_id"] == f"payments_by_invoice:{inv}"
    assert byinv["payment_ids"] == [r["payment_id"] for r in byinv["records"]]
