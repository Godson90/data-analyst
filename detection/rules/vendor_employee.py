"""VEND_EMP: vendor master data sharing bank account, address or phone with an employee."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

import pandas as pd

from detection.models import THRESHOLD_SOURCE, THRESHOLD_VERSION, Finding, money
from detection.normalize import norm_digits, norm_text

RULE_ID = "VEND_EMP"
RULE_VERSION = "1.0.0"
RULE_FUNC = "vendor_employee"

# (field, normalizer, score)
_FIELDS = (
    ("bank_account", norm_digits, 0.9),
    ("address", norm_text, 0.6),
    ("phone", norm_digits, 0.5),
)


def vendor_employee(data: dict[str, pd.DataFrame]) -> list[Finding]:
    vendors, employees, payments = data["vendors"], data["employees"], data["payments"]

    # field -> normalized value -> employee ids (None values are never indexed)
    index: dict[str, dict[str, list[str]]] = {f: defaultdict(list) for f, _, _ in _FIELDS}
    for rec in employees.to_dict("records"):
        for field, norm, _ in _FIELDS:
            val = norm(rec[field])
            if val is not None:
                index[field][val].append(rec["employee_id"])

    pays: dict[str, list[tuple[str, Decimal]]] = defaultdict(list)
    for r in payments.itertuples():
        pays[r.vendor_id].append((r.payment_id, r.amount))

    findings: list[Finding] = []
    for rec in vendors.to_dict("records"):
        matched: dict[str, list[tuple[str, float]]] = defaultdict(list)  # employee -> fields
        for field, norm, score in _FIELDS:
            val = norm(rec[field])
            if val is None:
                continue
            for emp in index[field].get(val, ()):
                matched[emp].append((field, score))
        if not matched:
            continue
        vid = rec["vendor_id"]
        vp = pays.get(vid, [])
        total = sum((a for _, a in vp if a > 0), Decimal(0))
        for emp in sorted(matched):
            fields = [f for f, _ in matched[emp]]
            findings.append(Finding(
                rule_id=RULE_ID, rule_version=RULE_VERSION, domain="vendor", entity_key=vid,
                evidence_ids=(f"vendor:{vid}", f"employee:{emp}", *(p for p, _ in vp)),
                amount_at_risk=money(total),
                reason=(f"Vendor shares {', '.join(fields)} with an employee; "
                        f"requires verification"),
                score=max(s for _, s in matched[emp]),
                parameters={"fields_checked": ",".join(f for f, _, _ in _FIELDS),
                            "fields_matched": ",".join(fields),
                            "threshold_source": THRESHOLD_SOURCE,
            "threshold_version": THRESHOLD_VERSION},
            ))
    return findings
