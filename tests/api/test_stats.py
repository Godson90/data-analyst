from __future__ import annotations

from decimal import Decimal

from api.cases import Case, CaseState
from api.stats import compute_stats
from detection.models import Finding


def _case(n: int, amount: str, state=CaseState.open, rule="R1", vendor="V1") -> Case:
    f = Finding(rule_id=rule, rule_version="1", domain="payments", entity_key=vendor,
                evidence_ids=(f"pay-{n}",), amount_at_risk=Decimal(amount),
                reason="Requires verification.", score=0.5)
    return Case(case_id=f.finding_id, finding=f, assignees=set(), state=state)


class FakeEvidence:
    def __init__(self, agency="DOT", months=None, names=None):
        self.agency, self.months, self.names = agency, months or {}, names or {}

    def primary_agency(self, finding):
        return self.agency

    def payment_months(self, finding):
        return self.months.get(finding.evidence_ids[0], [])

    def vendor_name(self, vendor_id):
        return self.names.get(vendor_id)


def test_amount_at_risk_only_open_and_follow_up():
    cases = [_case(1, "10.00"), _case(2, "5.50", CaseState.needs_follow_up),
             _case(3, "7.00", CaseState.confirmed), _case(4, "3.00", CaseState.not_an_exception)]
    assert compute_stats(cases, None)["totals"]["amount_at_risk"] == "15.50"


def test_confirm_rate_and_none_when_no_decisions():
    cases = [_case(1, "1", CaseState.confirmed), _case(2, "1", CaseState.confirmed),
             _case(3, "1", CaseState.referral_approved), _case(4, "1", CaseState.not_an_exception)]
    t = compute_stats(cases, None)["totals"]
    assert t["confirm_rate"] == 0.75
    assert t["referrals_approved"] == 1
    assert t["awaiting_referral"] == 2
    assert compute_stats([_case(1, "1")], None)["totals"]["confirm_rate"] is None


def test_by_state_has_all_six_keys():
    by_state = compute_stats([], None)["totals"]["by_state"]
    assert by_state == {s.value: 0 for s in CaseState}
    assert len(by_state) == 6


def test_pending_second_sign_off_counts_as_awaiting_referral_and_confirmed():
    cases = [_case(1, "1", CaseState.referral_pending_second), _case(2, "1", CaseState.confirmed),
             _case(3, "1", CaseState.not_an_exception)]
    t = compute_stats(cases, None)["totals"]
    assert t["awaiting_referral"] == 2 and t["referrals_approved"] == 0
    assert t["confirm_rate"] == round(2 / 3, 4)


def test_flagged_exposure_excludes_dismissed():
    cases = [_case(1, "10.00", CaseState.confirmed), _case(2, "99.00", CaseState.not_an_exception)]
    s = compute_stats(cases, None)
    assert s["by_rule"] == [{"rule_id": "R1", "count": 1, "amount": "10.00"}]
    assert s["top_vendors"][0]["amount"] == "10.00"
    assert s["agency_rule"] == [{"agency": "—", "rule_id": "R1", "count": 1, "amount": "10.00"}]


def test_top_vendors_limited_to_10_sorted_desc():
    cases = [_case(i, str(i), vendor=f"V{i}") for i in range(1, 13)]
    top = compute_stats(cases, FakeEvidence(names={"V12": "Acme"}))["top_vendors"]
    assert len(top) == 10
    assert [v["vendor_id"] for v in top][:2] == ["V12", "V11"]
    assert top[0]["name"] == "Acme" and top[1]["name"] is None
    amounts = [Decimal(v["amount"]) for v in top]
    assert amounts == sorted(amounts, reverse=True)


def test_agency_dash_without_evidence_index():
    rows = compute_stats([_case(1, "1.00")], None)["agency_rule"]
    assert rows[0]["agency"] == "—"
    rows = compute_stats([_case(1, "1.00")], FakeEvidence(agency="DOT"))["agency_rule"]
    assert rows[0]["agency"] == "DOT"


def test_monthly_uses_earliest_payment_month():
    cases = [_case(1, "10.00"), _case(2, "5.00"), _case(3, "1.00"),
             _case(4, "2.00", CaseState.not_an_exception)]
    ev = FakeEvidence(months={"pay-1": ["2026-02", "2026-03"], "pay-2": ["2026-02"],
                              "pay-4": ["2026-01"]})
    assert compute_stats(cases, ev)["monthly"] == [{"month": "2026-02", "amount": "15.00"}]
    assert compute_stats(cases, None)["monthly"] == []


def test_amounts_are_two_decimal_strings():
    s = compute_stats([_case(1, "0.10"), _case(2, "0.20")], None)
    assert s["totals"]["amount_at_risk"] == "0.30"
    assert s["by_rule"][0]["amount"] == "0.30"
    assert compute_stats([], None)["totals"]["amount_at_risk"] == "0.00"
