"""DUP_PAY: potential duplicate payments to the same vendor."""

from __future__ import annotations

from decimal import Decimal

import pandas as pd

from detection.models import Finding, money
from detection.normalize import norm_invoice

RULE_ID = "DUP_PAY"
RULE_VERSION = "1.0.0"
RULE_FUNC = "duplicate_payments"


def _edit_distance_le1(a: str, b: str) -> bool:
    if a == b:
        return True
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b, strict=True)) <= 1
    short, long_ = sorted((a, b), key=len)
    return any(long_[:i] + long_[i + 1:] == short for i in range(len(long_)))


def _clusters(sub: pd.DataFrame, window_days: int) -> list[pd.DataFrame]:
    """Split rows into clusters spanning at most window_days from the cluster's first payment."""
    sub = sub.sort_values(["pay_date", "payment_id"])
    out, start = [], 0
    dates = list(sub["pay_date"])
    for i in range(1, len(dates) + 1):
        if i == len(dates) or (dates[i] - dates[start]).days > window_days:
            out.append(sub.iloc[start:i])
            start = i
    return out


def _finding(vendor: str, grp: pd.DataFrame, score: float, near: bool) -> Finding:
    amounts = list(grp["amount"])
    risk = money(sum(amounts, Decimal(0)) - max(amounts))
    invs = ", ".join(sorted({str(x) for x in grp["invoice_no"]}))
    what = "similar invoice numbers" if near else "invoice"
    return Finding(
        rule_id=RULE_ID, rule_version=RULE_VERSION, domain="ap", entity_key=vendor,
        evidence_ids=tuple(grp["payment_id"]), amount_at_risk=risk,
        reason=(f"Potential duplicate payment: {len(grp)} payments to vendor {vendor} share "
                f"{what} {invs} and amount {amounts[0]}; requires verification"),
        score=score,
    )


def duplicate_payments(data: dict[str, pd.DataFrame], window_days: int = 90) -> list[Finding]:
    df = data["payments"].copy()
    df["inv"] = [norm_invoice(x) for x in df["invoice_no"]]
    df = df[df["inv"].notna()]

    # Drop reversal pairs: each negative cancels one positive with same vendor/invoice/|amount|.
    neg = df[df["amount"] < 0]
    drop: set[str] = set()
    if len(neg):
        pos_idx: dict[tuple, list[str]] = {}
        for r in df[df["amount"] > 0].sort_values(["pay_date", "payment_id"]).itertuples():
            pos_idx.setdefault((r.vendor_id, r.inv, r.amount), []).append(r.payment_id)
        for r in neg.itertuples():
            cands = pos_idx.get((r.vendor_id, r.inv, -r.amount))
            if cands:
                drop.add(cands.pop(0))
                drop.add(r.payment_id)
    pos = df[(df["amount"] > 0) & ~df["payment_id"].isin(drop)]

    findings: list[Finding] = []
    used: set[str] = set()
    for (vendor, _i, _amt), sub in pos.groupby(["vendor_id", "inv", "amount"], sort=True):
        for grp in _clusters(sub, window_days):
            if len(grp) >= 2:
                findings.append(_finding(vendor, grp, 0.95, near=False))
                used.update(grp["payment_id"])

    # Second pass: same vendor and amount, invoice numbers one edit apart.
    # Anchor-based, non-transitive grouping is intentional (keeps every member near the anchor).
    rest = pos[~pos["payment_id"].isin(used)]
    for (vendor, _amt), sub in rest.groupby(["vendor_id", "amount"], sort=True):
        if len(sub) < 2:
            continue
        rows = list(sub.sort_values(["pay_date", "payment_id"]).itertuples())
        seen: set[str] = set()
        for i, a in enumerate(rows):
            if a.payment_id in seen:
                continue
            members = [a]
            for b in rows[i + 1:]:
                if (b.payment_id not in seen and b.inv != a.inv
                        and _edit_distance_le1(a.inv, b.inv)
                        and abs((b.pay_date - a.pay_date).days) <= window_days):
                    members.append(b)
            if len(members) > 1:
                seen.update(m.payment_id for m in members)
                grp = sub[sub["payment_id"].isin([m.payment_id for m in members])]
                grp = grp.sort_values(["pay_date", "payment_id"])
                findings.append(_finding(vendor, grp, 0.75, near=True))
    return findings
