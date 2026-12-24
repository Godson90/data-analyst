"""SPLIT_PO: purchases split into sub-threshold parts to avoid a procurement limit."""

from __future__ import annotations

from decimal import Decimal

import pandas as pd

from detection.models import Finding, money

RULE_ID = "SPLIT_PO"
RULE_VERSION = "1.0.0"
RULE_FUNC = "split_purchases"

DEFAULT_THRESHOLD = money(5000)
_NO_CARDHOLDER = "\x00<none>"  # sentinel: null cardholders form their own group


def split_purchases(
    data: dict[str, pd.DataFrame],
    threshold: Decimal = DEFAULT_THRESHOLD,
    window_days: int = 7,
    min_parts: int = 2,
) -> list[Finding]:
    df = data["payments"]
    df = df[(df["amount"] > 0) & (df["amount"] < threshold)].copy()
    df["_card"] = [_NO_CARDHOLDER if pd.isna(c) else str(c) for c in df["cardholder_id"]]
    df = df.sort_values(["pay_date", "payment_id"])

    findings: list[Finding] = []
    for (vendor, agency, _card), sub in df.groupby(["vendor_id", "agency", "_card"], sort=True):
        rows = list(sub.itertuples())
        start = 0
        for i in range(1, len(rows) + 1):
            if i < len(rows) and (rows[i].pay_date - rows[start].pay_date).days <= window_days:
                continue
            grp = rows[start:i]
            start = i
            total = sum((r.amount for r in grp), Decimal(0))
            if len(grp) >= min_parts and total >= threshold:
                findings.append(Finding(
                    rule_id=RULE_ID, rule_version=RULE_VERSION, domain="ap", entity_key=vendor,
                    evidence_ids=tuple(r.payment_id for r in grp), amount_at_risk=money(total),
                    reason=(f"Potential split purchase: {len(grp)} payments under the "
                            f"{threshold:,.2f} limit within {window_days} days total "
                            f"{money(total)}; requires verification"),
                    score=min(0.9, round(0.6 + 0.1 * (len(grp) - 2), 10)),
                ))
    return findings
