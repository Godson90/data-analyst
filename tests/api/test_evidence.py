"""Evidence index and input verification."""

from __future__ import annotations

import json
from decimal import Decimal

import pandas as pd
import pytest

from api.evidence import EvidenceIndex, InputMismatch, verify_inputs
from detection.models import Finding
from detection.run import hash_frame


def _pay(pid, vid="V1", inv="INV-1", amt="4021.96", pay="2026-03-04", agency="DOT",
         po=None, card=None):
    return {"payment_id": pid, "vendor_id": vid, "invoice_no": inv,
            "invoice_date": pd.Timestamp("2026-02-01"), "pay_date": pd.Timestamp(pay),
            "amount": Decimal(amt), "agency": agency, "po_id": po, "cardholder_id": card}


def _inputs(payments, vendors=None, employees=None, exclusions=None):
    return {
        "payments": pd.DataFrame(payments),
        "vendors": pd.DataFrame(vendors or [
            {"vendor_id": "V1", "name": "Acme", "tin": "11-1111111",
             "address": "1 Main St", "bank_account": "000-123", "phone": "555 0100"}]),
        "employees": pd.DataFrame(employees or [
            {"employee_id": "E1", "name": "Jane Roe", "address": "9 Elm Ave",
             "bank_account": None, "phone": None}]),
        "exclusions": pd.DataFrame(exclusions or [
            {"source": "SAM", "name": "Other Co", "tin": "99-9999999"}]),
    }


def _finding(evidence, rule="DUP_PAY"):
    return Finding(rule_id=rule, rule_version="1", domain="ap", entity_key="V1",
                   evidence_ids=tuple(evidence), amount_at_risk=Decimal("1.00"),
                   reason="potential exception; requires verification", score=0.5)


def _manifest(inputs):
    return {"input_sha256": {k: hash_frame(v) for k, v in inputs.items()}}


def test_verify_inputs_passes_on_same_frames():
    inputs = _inputs([_pay("P1")])
    verify_inputs(inputs, _manifest(inputs))


def test_verify_inputs_names_each_mismatched_key():
    inputs = _inputs([_pay("P1")])
    manifest = _manifest(inputs)
    inputs["payments"] = pd.DataFrame([_pay("P1", amt="1.00")])
    with pytest.raises(InputMismatch) as e:
        verify_inputs(inputs, manifest)
    assert "payments" in str(e.value)
    assert "vendors" not in str(e.value)


def test_verify_inputs_missing_key_is_mismatch():
    inputs = _inputs([_pay("P1")])
    manifest = _manifest(inputs)
    del manifest["input_sha256"]["exclusions"]
    with pytest.raises(InputMismatch, match="exclusions"):
        verify_inputs(inputs, manifest)


def test_duplicate_payment_evidence_and_matching_fields():
    inputs = _inputs([
        _pay("P3", pay="2026-03-09", agency="DHS"),
        _pay("P1", pay="2026-03-04"),
        _pay("P2", pay="2026-03-06", po="PO1"),
    ])
    ev = EvidenceIndex(inputs).evidence(_finding(("P3", "P1", "P2")))
    assert [p["payment_id"] for p in ev["payments"]] == ["P1", "P2", "P3"]
    assert ev["matching_fields"] == ["vendor_id", "invoice_no", "amount"]
    p0 = ev["payments"][0]
    assert p0["amount"] == "4021.96"
    assert p0["pay_date"] == "2026-03-04"
    assert p0["invoice_date"] == "2026-02-01"
    assert p0["po_id"] is None and p0["cardholder_id"] is None
    assert set(p0) == {"payment_id", "pay_date", "invoice_no", "invoice_date", "amount",
                       "agency", "po_id", "cardholder_id"}
    assert ev["vendor"] is None and ev["employee"] is None and ev["exclusion"] is None


def test_vendor_employee_matching_fields_names_only():
    inputs = _inputs(
        [_pay("P1")],
        vendors=[{"vendor_id": "V1", "name": "Acme", "tin": "11-1111111",
                  "address": "1 Main St", "bank_account": "0012-3456", "phone": "555 0100"}],
        employees=[{"employee_id": "E1", "name": "Jane Roe", "address": "9 Elm Ave",
                    "bank_account": "00123456", "phone": "555 0199"}],
    )
    ev = EvidenceIndex(inputs).evidence(_finding(("vendor:V1", "employee:E1", "P1"), "VEND_EMP"))
    assert ev["matching_fields"] == ["bank_account"]
    assert ev["employee"] == {"employee_id": "E1"}
    assert ev["vendor"] == {"vendor_id": "V1", "name": "Acme"}
    blob = json.dumps(ev)
    assert "0012-3456" not in blob and "00123456" not in blob and "Jane" not in blob


def test_exclusion_basis_tin_vs_name():
    inputs = _inputs(
        [_pay("P1"), _pay("P2", vid="V2")],
        vendors=[
            {"vendor_id": "V1", "name": "Acme", "tin": "11-1111111",
             "address": None, "bank_account": None, "phone": None},
            {"vendor_id": "V2", "name": "Beta LLC", "tin": "22-2222222",
             "address": None, "bank_account": None, "phone": None},
        ],
        exclusions=[
            {"source": "SAM", "name": "Other Co", "tin": "99-9999999"},
            {"source": "OIG", "name": "Acme Corp", "tin": "111111111"},
            {"source": "OIG", "name": "BETA, LLC", "tin": None},
        ],
    )
    idx = EvidenceIndex(inputs)
    tin = idx.evidence(_finding(("vendor:V1", "exclusion:OIG:1", "P1"), "EXCL_MATCH"))
    assert tin["exclusion"] == {"source": "OIG", "listed_name": "Acme Corp", "basis": "tin"}
    assert tin["matching_fields"] == ["tin"]
    name = idx.evidence(_finding(("vendor:V2", "exclusion:OIG:2", "P2"), "EXCL_MATCH"))
    assert name["exclusion"] == {"source": "OIG", "listed_name": "BETA, LLC", "basis": "name"}
    assert name["matching_fields"] == ["name"]


def test_exclusion_index_is_position_not_label():
    """The rule uses enumerate() positions; a non-default frame index must not change that."""
    excl = pd.DataFrame(
        [{"source": "SAM", "name": "First", "tin": None},
         {"source": "SAM", "name": "Second", "tin": None}], index=[10, 20])
    inputs = _inputs([_pay("P1")], exclusions=excl.to_dict("records"))
    inputs["exclusions"].index = [10, 20]
    ev = EvidenceIndex(inputs).evidence(_finding(("vendor:V1", "exclusion:SAM:1"), "EXCL_MATCH"))
    assert ev["exclusion"]["listed_name"] == "Second"


def test_unknown_evidence_ids_are_skipped():
    ev = EvidenceIndex(_inputs([_pay("P1")])).evidence(_finding(("P404", "vendor:V404")))
    assert ev["payments"] == []
    assert ev["vendor"] is None
    assert ev["matching_fields"] == []


def test_primary_agency_majority_then_alpha():
    def agency(agencies):
        inputs = _inputs([_pay(f"P{i}", agency=a) for i, a in enumerate(agencies)])
        f = _finding([f"P{i}" for i in range(len(agencies))])
        return EvidenceIndex(inputs).primary_agency(f)

    assert agency(["DOT", "DHS", "DHS"]) == "DHS"
    assert agency(["DOT", "DHS"]) == "DHS"
    inputs = _inputs([_pay("P1")])
    assert EvidenceIndex(inputs).primary_agency(_finding(("vendor:V1",))) == "—"


def test_payment_months():
    inputs = _inputs([_pay("P2", pay="2026-04-01"), _pay("P1", pay="2026-03-04")])
    assert EvidenceIndex(inputs).payment_months(_finding(("P2", "P1"))) == ["2026-03", "2026-04"]


def test_vendor_name():
    idx = EvidenceIndex(_inputs([_pay("P1")]))
    assert idx.vendor_name("V1") == "Acme"
    assert idx.vendor_name("V9") is None
