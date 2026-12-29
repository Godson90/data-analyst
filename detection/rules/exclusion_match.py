"""EXCL_MATCH: vendors matching an exclusion/debarment list by TIN or name."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

import pandas as pd

from detection.models import THRESHOLD_SOURCE, THRESHOLD_VERSION, Finding, money
from detection.normalize import norm_digits, norm_text

RULE_ID = "EXCL_MATCH"
RULE_VERSION = "1.0.0"
RULE_FUNC = "exclusion_match"


def exclusion_match(data: dict[str, pd.DataFrame]) -> list[Finding]:
    vendors, exclusions, payments = data["vendors"], data["exclusions"], data["payments"]

    by_tin: dict[str, list[int]] = defaultdict(list)
    by_name: dict[str, list[int]] = defaultdict(list)
    excl = exclusions.to_dict("records")
    for i, x in enumerate(excl):
        tin, name = norm_digits(x["tin"]), norm_text(x["name"])
        if tin is not None:
            by_tin[tin].append(i)
        if name is not None:
            by_name[name].append(i)

    pays: dict[str, list[tuple[str, Decimal, pd.Timestamp]]] = defaultdict(list)
    for r in payments.itertuples():
        if r.amount > 0:
            pays[r.vendor_id].append((r.payment_id, r.amount, r.pay_date))

    has_date = "excluded_on" in exclusions.columns
    findings: list[Finding] = []
    for v in vendors.to_dict("records"):
        vid = v["vendor_id"]
        tin, name = norm_digits(v["tin"]), norm_text(v["name"])
        best: dict[int, tuple[float, str]] = {}
        for i in by_name.get(name, ()) if name is not None else ():
            best[i] = (0.5, "name-only match, confirm identity")
        for i in by_tin.get(tin, ()) if tin is not None else ():
            best[i] = (0.95, "TIN match")
        for i in sorted(best):
            score, how = best[i]
            x = excl[i]
            counted = pays.get(vid, [])
            if has_date and not pd.isna(x["excluded_on"]):
                counted = [p for p in counted if p[2] >= x["excluded_on"]]
            if not counted:
                continue
            total = sum((a for _, a, _ in counted), Decimal(0))
            findings.append(Finding(
                rule_id=RULE_ID, rule_version=RULE_VERSION, domain="vendor", entity_key=vid,
                evidence_ids=(f"vendor:{vid}", f"exclusion:{x['source']}:{i}",
                              *(p for p, _, _ in counted)),
                amount_at_risk=money(total),
                reason=(f"Vendor matches an exclusion list entry ({how}); "
                        f"qualifying payments total {money(total)}; "
                        f"requires verification"),
                score=score,
                parameters={"match": how, "payments_counted": "on or after excluded_on"
                            if has_date and not pd.isna(x["excluded_on"]) else "all positive",
                            "threshold_source": THRESHOLD_SOURCE,
            "threshold_version": THRESHOLD_VERSION},
            ))
    return findings
