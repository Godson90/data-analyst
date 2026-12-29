"""SPLIT_PO: purchases split into sub-threshold parts to avoid a procurement limit."""

from __future__ import annotations

from decimal import Decimal

import pandas as pd

from detection.models import THRESHOLD_SOURCE, THRESHOLD_VERSION, Finding, money

RULE_ID = "SPLIT_PO"
RULE_VERSION = "1.0.0"
RULE_FUNC = "split_purchases"

DEFAULT_THRESHOLD = money(5000)
# Sentinels: null keys form their own group and never group with a real value.
_NO_CARDHOLDER = "\x00<none>"
_NO_VENDOR = "\x00<no-vendor>"
_NO_AGENCY = "\x00<no-agency>"
_NO_VENDOR_KEY = "UNKNOWN_VENDOR"  # entity_key for findings on null-vendor rows


def split_purchases(
    data: dict[str, pd.DataFrame],
    threshold: Decimal = DEFAULT_THRESHOLD,
    window_days: int = 7,
    min_parts: int = 2,
) -> list[Finding]:
    df = data["payments"]
    df = df[(df["amount"] > 0) & (df["amount"] < threshold) & df["pay_date"].notna()].copy()
    df["_vendor"] = [_NO_VENDOR if pd.isna(v) else str(v) for v in df["vendor_id"]]
    df["_agency"] = [_NO_AGENCY if pd.isna(a) else str(a) for a in df["agency"]]
    df["_card"] = [_NO_CARDHOLDER if pd.isna(c) else str(c) for c in df["cardholder_id"]]
    df = df.sort_values(["pay_date", "payment_id"])

    findings: list[Finding] = []
    for (vendor, _agency, _card), sub in df.groupby(["_vendor", "_agency", "_card"], sort=True):
        rows = list(sub.itertuples())
        # Sliding window from every start row; merge qualifying windows that share payments.
        merged: list[list[int]] = []
        for i, start in enumerate(rows):
            j = i
            while j + 1 < len(rows) and (rows[j + 1].pay_date - start.pay_date).days <= window_days:
                j += 1
            total = sum((r.amount for r in rows[i:j + 1]), Decimal(0))
            if j - i + 1 >= min_parts and total >= threshold:
                if merged and i <= merged[-1][1]:
                    merged[-1][1] = max(merged[-1][1], j)
                else:
                    merged.append([i, j])
        for lo, hi in merged:
            grp = rows[lo:hi + 1]
            total = sum((r.amount for r in grp), Decimal(0))
            findings.append(Finding(
                rule_id=RULE_ID, rule_version=RULE_VERSION, domain="ap",
                entity_key=vendor if vendor != _NO_VENDOR else _NO_VENDOR_KEY,
                evidence_ids=tuple(r.payment_id for r in grp), amount_at_risk=money(total),
                reason=(f"Potential split purchase: {len(grp)} payments under the "
                        f"{threshold:,.2f} limit within {window_days} days total "
                        f"{money(total)}; requires verification"),
                score=min(0.9, round(0.6 + 0.1 * (len(grp) - 2), 10)),
                parameters={"threshold": str(money(threshold)), "window_days": str(window_days),
                            "min_parts": str(min_parts), "threshold_source": THRESHOLD_SOURCE,
            "threshold_version": THRESHOLD_VERSION},
            ))
    return findings
