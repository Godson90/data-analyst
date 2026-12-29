"""Dashboard statistics over a set of cases (server-side, Decimal money).

"Flagged exposure" (by rule, vendor, agency and month) sums every case except
``not_an_exception``. ``amount_at_risk`` sums only ``open`` and ``needs_follow_up``.
"""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from api.cases import Case, CaseState
from api.evidence import EvidenceIndex
from detection.models import money

_AT_RISK = frozenset({CaseState.open, CaseState.needs_follow_up})
_NO_AGENCY = "—"
_TOP_VENDORS = 10


def _rows(groups: dict, keys: tuple[str, ...]) -> list[dict]:
    return [
        {**dict(zip(keys, key, strict=True)), "count": count, "amount": str(money(total))}
        for key, (count, total) in groups.items()
    ]


def compute_stats(cases: list[Case], evidence: EvidenceIndex | None) -> dict:
    by_state = {s.value: 0 for s in CaseState}
    at_risk = Decimal(0)
    rules: dict[tuple, list] = defaultdict(lambda: [0, Decimal(0)])
    vendors: dict[tuple, list] = defaultdict(lambda: [0, Decimal(0)])
    agencies: dict[tuple, list] = defaultdict(lambda: [0, Decimal(0)])
    months: dict[str, Decimal] = defaultdict(Decimal)

    for case in cases:
        f = case.finding
        by_state[case.state.value] += 1
        if case.state in _AT_RISK:
            at_risk += f.amount_at_risk
        if case.state is CaseState.not_an_exception:
            continue
        agency = evidence.primary_agency(f) if evidence is not None else _NO_AGENCY
        for groups, key in ((rules, (f.rule_id,)), (vendors, (f.entity_key,)),
                            (agencies, (agency, f.rule_id))):
            groups[key][0] += 1
            groups[key][1] += f.amount_at_risk
        if evidence is not None:
            paid = evidence.payment_months(f)
            if paid:
                months[paid[0]] += f.amount_at_risk

    # a case awaiting its second referral sign-off is still awaiting referral
    confirmed = (by_state[CaseState.confirmed.value]
                 + by_state[CaseState.referral_pending_second.value])
    referred = by_state[CaseState.referral_approved.value]
    decided = confirmed + referred + by_state[CaseState.not_an_exception.value]

    top = sorted(_rows(vendors, ("vendor_id",)),
                 key=lambda r: (-Decimal(r["amount"]), r["vendor_id"]))[:_TOP_VENDORS]
    for row in top:
        row["name"] = evidence.vendor_name(row["vendor_id"]) if evidence is not None else None

    return {
        "totals": {
            "amount_at_risk": str(money(at_risk)),
            "cases": len(cases),
            "by_state": by_state,
            "confirm_rate": round((confirmed + referred) / decided, 4) if decided else None,
            "referrals_approved": referred,
            "awaiting_referral": confirmed,
        },
        "by_rule": sorted(_rows(rules, ("rule_id",)),
                          key=lambda r: (-Decimal(r["amount"]), r["rule_id"])),
        "top_vendors": [{"vendor_id": r["vendor_id"], "name": r["name"], "count": r["count"],
                         "amount": r["amount"]} for r in top],
        "agency_rule": sorted(_rows(agencies, ("agency", "rule_id")),
                              key=lambda r: (-Decimal(r["amount"]), r["agency"], r["rule_id"])),
        "monthly": [{"month": m, "amount": str(money(months[m]))} for m in sorted(months)],
    }
