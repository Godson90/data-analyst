import pandas as pd

from detection.models import money
from detection.rules import RULE_VERSIONS, RULES
from detection.rules.vendor_employee import vendor_employee
from detection.schemas import (
    EMPLOYEE_COLS,
    PAYMENT_COLS,
    VENDOR_COLS,
    validate_frame,
)
from scripts.synth import generate


def build(vendors, employees, payments=()):
    vb = {"name": "Acme", "tin": None, "address": None, "bank_account": None, "phone": None}
    eb = {"name": "Pat", "address": None, "bank_account": None, "phone": None}
    pb = {"agency": "DOH", "po_id": None, "cardholder_id": None, "invoice_date": "2025-01-01",
          "pay_date": "2025-03-01", "vendor_id": "V1"}
    v = pd.DataFrame([{**vb, **r} for r in vendors], columns=list(VENDOR_COLS))
    e = pd.DataFrame([{**eb, **r} for r in employees], columns=list(EMPLOYEE_COLS))
    p = pd.DataFrame([{**pb, "invoice_no": f"I-{r['payment_id']}", **r} for r in payments],
                     columns=list(PAYMENT_COLS))
    return {
        "payments": validate_frame(p, PAYMENT_COLS, "payment_id"),
        "vendors": validate_frame(v, VENDOR_COLS, "vendor_id"),
        "employees": validate_frame(e, EMPLOYEE_COLS, "employee_id"),
    }


def test_registered():
    assert RULES["VEND_EMP"] is vendor_employee
    assert RULE_VERSIONS["VEND_EMP"] == "1.0.0"


def test_shared_bank_account_flagged():
    d = build([{"vendor_id": "V1", "bank_account": "1234-5678"}],
              [{"employee_id": "E1", "bank_account": "12345678"}],
              [{"payment_id": "P1", "amount": "100.00"},
               {"payment_id": "P2", "amount": "50.00"},
               {"payment_id": "P3", "amount": "-20.00"}])
    f = vendor_employee(d)
    assert len(f) == 1
    assert f[0].score == 0.9 and f[0].domain == "vendor" and f[0].entity_key == "V1"
    assert f[0].evidence_ids == ("vendor:V1", "employee:E1", "P1", "P2", "P3")
    assert f[0].amount_at_risk == money("150.00")
    assert "bank_account" in f[0].reason and "requires verification" in f[0].reason
    assert "12345678" not in f[0].reason


def test_address_variants_match():
    d = build([{"vendor_id": "V1", "address": "12 Main St."}],
              [{"employee_id": "E1", "address": "12 main street"}])
    f = vendor_employee(d)
    assert len(f) == 1 and f[0].score == 0.6
    assert f[0].amount_at_risk == money(0)


def test_max_score_and_all_fields_listed():
    d = build([{"vendor_id": "V1", "address": "1 A St", "phone": "555-1111"}],
              [{"employee_id": "E1", "address": "1 a street", "phone": "(555) 1111"}])
    f = vendor_employee(d)
    assert len(f) == 1 and f[0].score == 0.6
    assert "address" in f[0].reason and "phone" in f[0].reason


def test_null_fields_never_match():
    d = build([{"vendor_id": "V1", "bank_account": "", "address": float("nan")}],
              [{"employee_id": "E1", "bank_account": "", "address": None}])
    assert vendor_employee(d) == []


def test_one_finding_per_pair():
    d = build([{"vendor_id": "V1", "phone": "5551111"}],
              [{"employee_id": "E1", "phone": "555-1111"}, {"employee_id": "E2", "phone": "5551111"}])
    assert len(vendor_employee(d)) == 2


def test_input_not_mutated():
    d = build([{"vendor_id": "V1", "phone": "5551111"}],
              [{"employee_id": "E1", "phone": "5551111"}],
              [{"payment_id": "P1", "amount": "1.00"}])
    before = {k: v.copy() for k, v in d.items()}
    vendor_employee(d)
    for k in d:
        pd.testing.assert_frame_equal(d[k], before[k])


def test_synth_recall():
    s = generate(7)
    d = {
        "payments": validate_frame(s["payments"], PAYMENT_COLS, "payment_id"),
        "vendors": validate_frame(s["vendors"], VENDOR_COLS, "vendor_id"),
        "employees": validate_frame(s["employees"], EMPLOYEE_COLS, "employee_id"),
    }
    findings = vendor_employee(d)
    truth = s["truth"]
    rows = truth[truth.rule_id == "VEND_EMP"].payment_ids
    assert len(rows) > 0
    for ids in rows:
        want = set(ids.split(","))
        assert any(want <= set(f.evidence_ids) for f in findings), want
