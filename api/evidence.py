"""Read-only view of the exact input rows behind a finding.

Only identifiers, dates, amounts and the *names* of matched fields are exposed;
bank accounts, addresses, phones and employee names never leave this module.
"""

from __future__ import annotations

from collections import Counter

import pandas as pd

from detection.models import Finding, money
from detection.normalize import norm_digits, norm_text
from detection.run import hash_frame

_PAYMENT_MATCH_FIELDS = ("vendor_id", "invoice_no", "amount", "po_id", "cardholder_id", "agency")
_VEND_EMP_FIELDS = (("address", norm_text), ("bank_account", norm_digits), ("phone", norm_digits))
_NO_AGENCY = "—"


class InputMismatch(RuntimeError):
    """The loaded inputs are not the ones a detection run was computed from."""


def verify_inputs(inputs: dict[str, pd.DataFrame], manifest: dict) -> None:
    expected = manifest.get("input_sha256", {})
    bad = sorted(
        k for k in set(inputs) | set(expected)
        if k not in inputs or k not in expected or hash_frame(inputs[k]) != expected[k]
    )
    if bad:
        raise InputMismatch(f"inputs do not match the run manifest: {', '.join(bad)}")


def _clean(v: object) -> object:
    return None if v is None or bool(pd.isna(v)) else v


def _date(v: object) -> str | None:
    v = _clean(v)
    return None if v is None else pd.Timestamp(v).strftime("%Y-%m-%d")


class EvidenceIndex:
    def __init__(self, inputs: dict[str, pd.DataFrame]) -> None:
        self._payments = {r["payment_id"]: r for r in inputs["payments"].to_dict("records")}
        self._vendors = {r["vendor_id"]: r for r in inputs["vendors"].to_dict("records")}
        self._employees = {r["employee_id"]: r for r in inputs["employees"].to_dict("records")}
        # Position in the frame: exclusion_match emits enumerate() positions, not index labels.
        self._exclusions = inputs["exclusions"].to_dict("records")

    @classmethod
    def from_db(cls, pool) -> EvidenceIndex:
        from db.source import read_inputs

        return cls(read_inputs(pool))

    def _payment_rows(self, finding: Finding) -> list[dict]:
        rows = [self._payments[e] for e in finding.evidence_ids if e in self._payments]
        return sorted(rows, key=lambda r: (pd.Timestamp(r["pay_date"]), r["payment_id"]))

    def _lookup(self, finding: Finding, prefix: str, table: dict) -> dict | None:
        for e in finding.evidence_ids:
            if e.startswith(prefix) and e[len(prefix):] in table:
                return table[e[len(prefix):]]
        return None

    def _exclusion(self, finding: Finding) -> dict | None:
        for e in finding.evidence_ids:
            if not e.startswith("exclusion:"):
                continue
            try:
                pos = int(e.rsplit(":", 1)[1])
            except ValueError:
                continue
            if 0 <= pos < len(self._exclusions):
                return self._exclusions[pos]
        return None

    def evidence(self, finding: Finding) -> dict:
        rows = self._payment_rows(finding)
        vendor = self._lookup(finding, "vendor:", self._vendors)
        employee = self._lookup(finding, "employee:", self._employees)
        excl = self._exclusion(finding)

        matching: list[str] = []
        exclusion = None
        if finding.rule_id == "VEND_EMP":
            if vendor is not None and employee is not None:
                matching = [
                    f for f, norm in _VEND_EMP_FIELDS
                    if norm(vendor[f]) is not None and norm(vendor[f]) == norm(employee[f])
                ]
        elif finding.rule_id == "EXCL_MATCH":
            if excl is not None:
                vtin = norm_digits(vendor["tin"]) if vendor is not None else None
                basis = "tin" if vtin is not None and vtin == norm_digits(excl["tin"]) else "name"
                exclusion = {"source": excl["source"], "listed_name": excl["name"], "basis": basis}
                matching = [basis]
        elif len(rows) >= 2:
            matching = [
                f for f in _PAYMENT_MATCH_FIELDS
                if _clean(rows[0][f]) is not None
                and all(_clean(r[f]) == _clean(rows[0][f]) for r in rows)
            ]

        return {
            "payments": [
                {
                    "payment_id": r["payment_id"],
                    "pay_date": _date(r["pay_date"]),
                    "invoice_no": _clean(r["invoice_no"]),
                    "invoice_date": _date(r["invoice_date"]),
                    "amount": None if _clean(r["amount"]) is None else str(money(r["amount"])),
                    "agency": _clean(r["agency"]),
                    "po_id": _clean(r["po_id"]),
                    "cardholder_id": _clean(r["cardholder_id"]),
                }
                for r in rows
            ],
            "matching_fields": matching,
            "vendor": None if vendor is None else
            {"vendor_id": vendor["vendor_id"], "name": vendor["name"]},
            "employee": None if employee is None else {"employee_id": employee["employee_id"]},
            "exclusion": exclusion,
        }

    def primary_agency(self, finding: Finding) -> str:
        counts = Counter(
            r["agency"] for r in self._payment_rows(finding) if _clean(r["agency"]) is not None
        )
        if not counts:
            return _NO_AGENCY
        return min(counts, key=lambda a: (-counts[a], a))

    def payment_months(self, finding: Finding) -> list[str]:
        return sorted(
            pd.Timestamp(r["pay_date"]).strftime("%Y-%m") for r in self._payment_rows(finding)
        )

    def vendor_name(self, vendor_id: str) -> str | None:
        v = self._vendors.get(vendor_id)
        return None if v is None else v["name"]
