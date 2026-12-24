from decimal import Decimal

import pandas as pd
import pytest

from detection.schemas import PAYMENT_COLS, SchemaError, validate_frame


def frame(**over):
    row = {
        "payment_id": "P1", "vendor_id": "V1", "invoice_no": "A1",
        "invoice_date": "2025-01-01", "pay_date": "2025-01-15", "amount": "10.005",
        "agency": "DOT", "po_id": None, "cardholder_id": None,
    }
    row.update(over)
    return pd.DataFrame([row])


def test_valid_frame_converts_types():
    out = validate_frame(frame(), PAYMENT_COLS, "payment_id")
    assert out["amount"].iloc[0] == Decimal("10.01")
    assert pd.api.types.is_datetime64_any_dtype(out["pay_date"])
    assert pd.api.types.is_datetime64_any_dtype(out["invoice_date"])


def test_missing_column_raises():
    with pytest.raises(SchemaError):
        validate_frame(frame().drop(columns=["amount"]), PAYMENT_COLS, "payment_id")


def test_duplicate_key_raises():
    df = pd.concat([frame(), frame()], ignore_index=True)
    with pytest.raises(SchemaError):
        validate_frame(df, PAYMENT_COLS, "payment_id")


def test_null_key_raises():
    with pytest.raises(SchemaError):
        validate_frame(frame(payment_id=None), PAYMENT_COLS, "payment_id")


def test_does_not_mutate_input():
    df = frame()
    validate_frame(df, PAYMENT_COLS, "payment_id")
    assert df["amount"].iloc[0] == "10.005"


def test_key_none_skips_key_checks():
    from detection.schemas import EXCLUSION_COLS

    df = pd.DataFrame({"source": ["S", "S"], "name": ["a", "a"], "tin": [None, None]})
    assert len(validate_frame(df, EXCLUSION_COLS)) == 2
