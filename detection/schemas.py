"""Canonical column schemas and frame validation."""

from __future__ import annotations

import pandas as pd

from detection.models import money

PAYMENT_COLS = (
    "payment_id", "vendor_id", "invoice_no", "invoice_date", "pay_date",
    "amount", "agency", "po_id", "cardholder_id",
)
VENDOR_COLS = ("vendor_id", "name", "tin", "address", "bank_account", "phone")
EMPLOYEE_COLS = ("employee_id", "name", "address", "bank_account", "phone")
EXCLUSION_COLS = ("source", "name", "tin")  # optional extra column: excluded_on (date)

_DATE_COLS = ("invoice_date", "pay_date", "excluded_on")


class SchemaError(ValueError):
    pass


def validate_frame(df: pd.DataFrame, cols: tuple[str, ...], key: str | None = None) -> pd.DataFrame:
    missing = [c for c in cols if c not in df.columns]
    if missing:
        raise SchemaError(f"missing columns: {missing}")
    if key is not None:
        if key not in cols:
            raise SchemaError(f"key {key!r} not in schema")
        if df[key].isna().any():
            raise SchemaError(f"null values in key {key!r}")
        if df[key].duplicated().any():
            raise SchemaError(f"duplicate values in key {key!r}")
    out = df.copy()
    if "amount" in cols:
        out["amount"] = pd.Series(
            [None if pd.isna(a) else money(a if not isinstance(a, float) else str(a))
             for a in out["amount"]],
            index=out.index, dtype=object,
        )
    for c in _DATE_COLS:
        if c in out.columns:
            out[c] = pd.to_datetime(out[c])
    return out
