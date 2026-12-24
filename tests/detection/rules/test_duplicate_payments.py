import pandas as pd

from detection.rules import RULE_VERSIONS, RULES
from detection.rules.duplicate_payments import duplicate_payments
from detection.schemas import PAYMENT_COLS, validate_frame
from scripts.synth import generate


def frame(rows):
    base = {"agency": "DOH", "po_id": None, "cardholder_id": None, "invoice_date": "2025-01-01"}
    recs = [{**base, **r} for r in rows]
    return validate_frame(pd.DataFrame(recs)[list(PAYMENT_COLS)], PAYMENT_COLS, "payment_id")


def row(pid, inv, amount="100.00", pay_date="2025-02-01", vendor="V1"):
    return {"payment_id": pid, "vendor_id": vendor, "invoice_no": inv,
            "amount": amount, "pay_date": pay_date}


def run(rows):
    return duplicate_payments({"payments": frame(rows)})


def test_registered():
    assert RULES["DUP_PAY"] is duplicate_payments
    assert RULE_VERSIONS["DUP_PAY"] == "1.0.0"


def test_exact_duplicate_flagged():
    f = run([row("A", "INV-1"), row("B", "INV-1", pay_date="2025-02-10")])
    assert len(f) == 1
    assert f[0].evidence_ids == ("A", "B")
    assert str(f[0].amount_at_risk) == "100.00"
    assert f[0].entity_key == "V1" and f[0].domain == "ap" and f[0].score == 0.95


def test_invoice_normalization_variants():
    assert len(run([row("A", "INV-0042"), row("B", "42")])) == 1


def test_reversal_pair_not_flagged():
    assert run([row("A", "INV-1"), row("B", "INV-1", amount="-100.00")]) == []


def test_blank_invoice_numbers_never_match():
    assert run([row("A", None), row("B", None), row("C", ""), row("D", "")]) == []


def test_outside_window_not_flagged():
    assert run([row("A", "INV-1"), row("B", "INV-1", pay_date="2025-05-03")]) == []


def test_different_vendor_or_amount_not_flagged():
    assert run([row("A", "1"), row("B", "1", vendor="V2"), row("C", "1", amount="5.00")]) == []


def test_near_invoice_lower_score():
    f = run([row("A", "10234"), row("B", "102345")])
    assert len(f) == 1 and f[0].score == 0.75


def test_reason_is_neutral():
    f = run([row("A", "INV-1"), row("B", "INV-1")])
    assert "requires verification" in f[0].reason


def test_synth_recall():
    d = generate(7)
    p = validate_frame(d["payments"], PAYMENT_COLS, "payment_id")
    findings = duplicate_payments({"payments": p})
    truth = d["truth"]
    for ids in truth[truth.rule_id == "DUP_PAY"].payment_ids:
        want = set(ids.split(","))
        assert any(want <= set(f.evidence_ids) for f in findings), want
    flagged = {i for f in findings for i in f.evidence_ids}
    for ids in truth[truth.rule_id == "REVERSAL_NOT_FLAGGED"].payment_ids:
        assert not (set(ids.split(",")) & flagged)


def test_chain_longer_than_window_split():
    rows = [row(f"P{i}", "INV-1", pay_date=d)
            for i, d in enumerate(["2025-01-01", "2025-03-02", "2025-05-01", "2025-06-30"])]
    f = run(rows)
    assert len(f) == 2 and all(len(x.evidence_ids) == 2 for x in f)


def test_recurring_sequential_invoices_not_flagged():
    rows = [row(f"P{i}", f"RENT-100{i}", amount="2500.00", pay_date=f"2025-0{i + 1}-01")
            for i in range(6)]
    assert run(rows) == []


def test_near_invoice_confusable_flagged():
    f = run([row("A", "INV-1O23", pay_date="2025-02-01"),
             row("B", "INV-1023", pay_date="2025-02-06")])
    assert len(f) == 1 and f[0].score == 0.75


def test_near_invoice_outside_14_days_not_flagged():
    assert run([row("A", "10234", pay_date="2025-02-01"),
                row("B", "1O234", pay_date="2025-02-16")]) == []


def test_near_invoice_insert_delete_within_14_days_flagged():
    assert len(run([row("A", "10234", pay_date="2025-02-01"),
                    row("B", "102345", pay_date="2025-02-15")])) == 1


def test_null_pay_date_rows_skipped():
    rows = [row("A", "INV-1", pay_date=None), row("B", "INV-1", pay_date=None),
            row("C", "INV-1", pay_date="2025-02-01")]
    assert run(rows) == []
    assert run([row("A", "10234", pay_date=None), row("B", "10235", pay_date="2025-02-01")]) == []


def test_reason_has_no_invoice_numbers():
    f = run([row("A", "CRIME 7"), row("B", "CRIME 7")])
    assert len(f) == 1 and "CRIME" not in f[0].reason
