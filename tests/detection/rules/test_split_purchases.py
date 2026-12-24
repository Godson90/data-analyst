from decimal import Decimal

import pandas as pd

from detection.models import money
from detection.rules import RULE_VERSIONS, RULES
from detection.rules.split_purchases import split_purchases
from detection.schemas import PAYMENT_COLS, validate_frame
from scripts.synth import generate


def frame(rows):
    base = {"agency": "DOH", "po_id": None, "cardholder_id": None, "invoice_date": "2025-01-01",
            "vendor_id": "V1"}
    recs = [{**base, **r} for r in rows]
    return validate_frame(pd.DataFrame(recs)[list(PAYMENT_COLS)], PAYMENT_COLS, "payment_id")


def row(pid, amount, day, **kw):
    return {"payment_id": pid, "invoice_no": f"I-{pid}", "amount": amount,
            "pay_date": f"2025-03-{day:02d}", **kw}


def run(rows, **kw):
    return split_purchases({"payments": frame(rows)}, **kw)


def test_registered():
    assert RULES["SPLIT_PO"] is split_purchases
    assert RULE_VERSIONS["SPLIT_PO"] == "1.0.0"


def test_two_parts_over_threshold_flagged():
    f = run([row("A", "2600.00", 1), row("B", "2600.00", 4)])
    assert len(f) == 1
    assert f[0].evidence_ids == ("A", "B")
    assert f[0].amount_at_risk == money("5200.00")
    assert f[0].score == 0.6 and f[0].domain == "ap" and f[0].entity_key == "V1"
    assert "requires verification" in f[0].reason


def test_single_payment_over_threshold_not_split():
    assert run([row("A", "6000.00", 1)]) == []


def test_payments_at_or_over_threshold_excluded_from_parts():
    assert run([row("A", "5000.00", 1), row("B", "100.00", 2)]) == []


def test_below_threshold_sum_not_flagged():
    assert run([row("A", "2000.00", 1), row("B", "2000.00", 2)]) == []


def test_parts_spread_beyond_window_not_flagged():
    assert run([row("A", "2600.00", 1), row("B", "2600.00", 20)]) == []


def test_overlapping_windows_emit_one_finding():
    f = run([row(c, "1300.00", d) for c, d in zip("ABCD", (1, 2, 3, 4), strict=True)])
    assert len(f) == 1 and len(f[0].evidence_ids) == 4
    assert f[0].score == 0.8 and f[0].amount_at_risk == money("5200.00")


def test_score_capped():
    f = run([row(f"P{i}", "1000.00", 1 + i % 3) for i in range(9)])
    assert len(f) == 1 and f[0].score == 0.9


def test_threshold_parameter_respected():
    rows = [row("A", "2600.00", 1), row("B", "2600.00", 2)]
    assert run(rows, threshold=Decimal(10000)) == []
    assert len(run(rows, threshold=Decimal(5000))) == 1


def test_reversals_ignored():
    assert run([row("A", "2600.00", 1), row("B", "-2600.00", 2), row("C", "2600.00", 9)]) == []


def test_groups_separate_by_vendor_agency_cardholder():
    assert run([row("A", "2600.00", 1), row("B", "2600.00", 2, vendor_id="V2")]) == []
    assert run([row("A", "2600.00", 1), row("B", "2600.00", 2, agency="DOT")]) == []
    assert run([row("A", "2600.00", 1, cardholder_id="C1"), row("B", "2600.00", 2)]) == []
    f = run([row("A", "2600.00", 1, cardholder_id="C1"),
             row("B", "2600.00", 2, cardholder_id="C1")])
    assert len(f) == 1


def test_null_cardholders_group_together():
    assert len(run([row("A", "2600.00", 1), row("B", "2600.00", 2)])) == 1


def test_input_not_mutated():
    df = frame([row("A", "2600.00", 1), row("B", "2600.00", 2)])
    before = df.copy()
    split_purchases({"payments": df})
    pd.testing.assert_frame_equal(df, before)


def test_synth_recall():
    d = generate(7)
    p = validate_frame(d["payments"], PAYMENT_COLS, "payment_id")
    findings = split_purchases({"payments": p})
    truth = d["truth"]
    for ids in truth[truth.rule_id == "SPLIT_PO"].payment_ids:
        want = set(ids.split(","))
        assert any(want <= set(f.evidence_ids) for f in findings), want
    flagged = {i for f in findings for i in f.evidence_ids}
    for ids in truth[truth.rule_id == "REVERSAL_NOT_FLAGGED"].payment_ids:
        assert not (set(ids.split(",")) & flagged)


def test_unrelated_small_payment_does_not_hide_split():
    f = run([row("S", "100.00", 1), row("A", "2600.00", 6), row("B", "2600.00", 9)])
    assert len(f) == 1
    assert f[0].evidence_ids == ("A", "B")
    assert f[0].amount_at_risk == money("5200.00")


def test_small_payment_included_when_its_window_qualifies():
    f = run([row("S", "100.00", 1), row("A", "2600.00", 3), row("B", "2600.00", 6)])
    assert len(f) == 1 and f[0].evidence_ids == ("S", "A", "B")


def test_null_agency_rows_not_dropped():
    f = run([row("A", "2600.00", 1, agency=None), row("B", "2600.00", 2, agency=None)])
    assert len(f) == 1 and f[0].evidence_ids == ("A", "B")
    assert run([row("A", "2600.00", 1, agency=None), row("B", "2600.00", 2)]) == []


def test_null_vendor_rows_not_dropped():
    f = run([row("A", "2600.00", 1, vendor_id=None), row("B", "2600.00", 2, vendor_id=None)])
    assert len(f) == 1
    assert run([row("A", "2600.00", 1, vendor_id=None), row("B", "2600.00", 2)]) == []


def test_null_pay_date_rows_skipped():
    rows = [row("A", "2600.00", 1), row("B", "2600.00", 2)]
    rows[1]["pay_date"] = None
    assert run(rows) == []
