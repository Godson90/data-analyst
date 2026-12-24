import pandas as pd

from detection.models import money
from detection.rules import RULE_VERSIONS, RULES
from detection.rules.exclusion_match import exclusion_match
from detection.schemas import (
    EXCLUSION_COLS,
    PAYMENT_COLS,
    VENDOR_COLS,
    validate_frame,
)
from scripts.synth import generate


def build(vendors, exclusions, payments=()):
    vb = {"name": "Acme", "tin": None, "address": None, "bank_account": None, "phone": None}
    xb = {"source": "SAM", "name": "Other Co", "tin": None}
    pb = {"agency": "DOH", "po_id": None, "cardholder_id": None, "invoice_date": "2025-01-01",
          "vendor_id": "V1"}
    v = pd.DataFrame([{**vb, **r} for r in vendors], columns=list(VENDOR_COLS))
    cols = list(EXCLUSION_COLS) + (["excluded_on"] if any("excluded_on" in r for r in exclusions)
                                   else [])
    x = pd.DataFrame([{**xb, **r} for r in exclusions], columns=cols)
    p = pd.DataFrame([{**pb, "invoice_no": f"I-{r['payment_id']}", **r} for r in payments],
                     columns=list(PAYMENT_COLS))
    return {
        "payments": validate_frame(p, PAYMENT_COLS, "payment_id"),
        "vendors": validate_frame(v, VENDOR_COLS, "vendor_id"),
        "exclusions": validate_frame(x, EXCLUSION_COLS),
    }


def pay(pid, amount, date="2025-03-01"):
    return {"payment_id": pid, "amount": amount, "pay_date": date}


def test_registered():
    assert RULES["EXCL_MATCH"] is exclusion_match
    assert RULE_VERSIONS["EXCL_MATCH"] == "1.0.0"


def test_tin_match_flagged():
    d = build([{"vendor_id": "V1", "tin": "98-1234567"}],
              [{"tin": "981234567", "source": "OIG"}], [pay("P1", "10.00")])
    f = exclusion_match(d)
    assert len(f) == 1
    assert f[0].score == 0.95 and f[0].domain == "vendor" and f[0].entity_key == "V1"
    assert f[0].evidence_ids == ("vendor:V1", "exclusion:OIG:0", "P1")
    assert "requires verification" in f[0].reason and "981234567" not in f[0].reason


def test_tin_match_beats_name_match():
    d = build([{"vendor_id": "V1", "name": "Acme Inc.", "tin": "111111111"}],
              [{"name": "ACME INC", "tin": None, "source": "A"},
               {"name": "Acme Inc", "tin": "11-1111111", "source": "B"}],
              [pay("P1", "10.00")])
    f = exclusion_match(d)
    assert len(f) == 2
    by = {x.evidence_ids[1]: x for x in f}
    assert by["exclusion:B:1"].score == 0.95
    assert by["exclusion:A:0"].score == 0.5


def test_name_only_reason_says_confirm_identity():
    d = build([{"vendor_id": "V1", "name": "Acme, Inc."}],
              [{"name": "acme inc"}], [pay("P1", "10.00")])
    f = exclusion_match(d)
    assert len(f) == 1 and f[0].score == 0.5
    assert "name-only match, confirm identity" in f[0].reason
    assert "requires verification" in f[0].reason


def test_null_tin_never_matches():
    d = build([{"vendor_id": "V1", "name": "Zed", "tin": None}],
              [{"name": "Other", "tin": None}, {"name": "Other2", "tin": ""}],
              [pay("P1", "10.00")])
    assert exclusion_match(d) == []


def test_only_payments_on_or_after_excluded_on_count():
    d = build([{"vendor_id": "V1", "tin": "111111111"}],
              [{"tin": "111111111", "excluded_on": "2025-03-01"}],
              [pay("P0", "99.00", "2025-02-28"), pay("P1", "10.00", "2025-03-01"),
               pay("P2", "5.00", "2025-04-01"), pay("P3", "-3.00", "2025-04-02")])
    f = exclusion_match(d)
    assert len(f) == 1
    assert f[0].evidence_ids == ("vendor:V1", "exclusion:SAM:0", "P1", "P2")
    assert f[0].amount_at_risk == money("15.00")


def test_no_payments_after_exclusion_no_finding():
    d = build([{"vendor_id": "V1", "tin": "111111111"}],
              [{"tin": "111111111", "excluded_on": "2025-03-01"}],
              [pay("P0", "99.00", "2025-02-28")])
    assert exclusion_match(d) == []


def test_without_excluded_on_all_positive_count():
    d = build([{"vendor_id": "V1", "tin": "111111111"}],
              [{"tin": "111111111"}],
              [pay("P0", "99.00", "2020-01-01"), pay("P1", "-4.00")])
    f = exclusion_match(d)
    assert f[0].amount_at_risk == money("99.00") and "P1" not in f[0].evidence_ids


def test_input_not_mutated():
    d = build([{"vendor_id": "V1", "tin": "111111111"}],
              [{"tin": "111111111", "excluded_on": "2025-03-01"}], [pay("P1", "1.00")])
    before = {k: v.copy() for k, v in d.items()}
    exclusion_match(d)
    for k in d:
        pd.testing.assert_frame_equal(d[k], before[k])


def test_synth_recall():
    s = generate(7)
    d = {
        "payments": validate_frame(s["payments"], PAYMENT_COLS, "payment_id"),
        "vendors": validate_frame(s["vendors"], VENDOR_COLS, "vendor_id"),
        "exclusions": validate_frame(s["exclusions"], EXCLUSION_COLS),
    }
    findings = exclusion_match(d)
    truth = s["truth"]
    rows = truth[truth.rule_id == "EXCL_MATCH"].payment_ids
    assert len(rows) > 0
    for ids in rows:
        want = set(ids.split(","))
        assert any(want <= set(f.evidence_ids) for f in findings), want
