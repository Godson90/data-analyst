from dataclasses import replace
from decimal import Decimal

import pytest

from detection.language import AccusatoryLanguageError
from detection.models import Finding, money


def make(**kw):
    base = {
        "rule_id": "DUP_PAY",
        "rule_version": "1.0.0",
        "domain": "ap",
        "entity_key": "V1",
        "evidence_ids": ("p2", "p1"),
        "amount_at_risk": money(5),
        "reason": "Potential duplicate payment requires verification",
        "score": 0.9,
    }
    base.update(kw)
    return Finding(**base)


def test_money_quantizes():
    assert money("10.005") == Decimal("10.01")


def test_money_accepts_int_and_decimal():
    assert money(3) == Decimal("3.00")
    assert money(Decimal("1.234")) == Decimal("1.23")


def test_finding_id_stable_regardless_of_evidence_order():
    a = make()
    b = replace(a, evidence_ids=("p1", "p2"))
    assert a.finding_id == b.finding_id


def test_finding_id_differs_by_rule_version():
    assert make().finding_id != make(rule_version="1.0.1").finding_id


def test_finding_requires_evidence():
    with pytest.raises(ValueError):
        make(evidence_ids=())


@pytest.mark.parametrize("s", [-0.1, 1.1])
def test_finding_score_range(s):
    with pytest.raises(ValueError):
        make(score=s)


def test_finding_rejects_accusatory_reason():
    with pytest.raises(AccusatoryLanguageError):
        make(reason="Vendor committed fraud")
