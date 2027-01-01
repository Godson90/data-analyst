from decimal import Decimal

import pandas as pd

from detection.normalize import norm_digits, norm_invoice, norm_text
from detection.schemas import (
    EMPLOYEE_COLS,
    EXCLUSION_COLS,
    PAYMENT_COLS,
    VENDOR_COLS,
    validate_frame,
)
from scripts.synth import generate


def test_deterministic():
    a, b = generate(7), generate(7)
    assert a.keys() == b.keys()
    for k in a:
        pd.testing.assert_frame_equal(a[k], b[k])


def test_truth_counts_and_schemas():
    d = generate(7)
    assert set(d) == {"payments", "vendors", "employees", "exclusions", "truth"}
    counts = d["truth"]["rule_id"].value_counts().to_dict()
    assert counts == {
        "DUP_PAY": 25, "SPLIT_PO": 10, "VEND_EMP": 5, "EXCL_MATCH": 5,
        "REVERSAL_NOT_FLAGGED": 20,
    }
    assert list(d["truth"].columns) == ["rule_id", "payment_ids"]
    p = validate_frame(d["payments"], PAYMENT_COLS, "payment_id")
    validate_frame(d["vendors"], VENDOR_COLS, "vendor_id")
    validate_frame(d["employees"], EMPLOYEE_COLS, "employee_id")
    assert set(EXCLUSION_COLS) <= set(d["exclusions"].columns)
    assert "excluded_on" in d["exclusions"].columns
    assert len(p) >= 5000


def _ids(row):
    return row.payment_ids.split(",")


def test_truth_semantics():
    d = generate(7)
    p = validate_frame(d["payments"], PAYMENT_COLS, "payment_id").set_index("payment_id")
    t = d["truth"]
    for r in t[t.rule_id == "DUP_PAY"].itertuples():
        g = p.loc[_ids(r)]
        assert len(g) >= 2
        assert g["vendor_id"].nunique() == 1
        assert g["invoice_no"].map(norm_invoice).nunique() == 1
        assert g["amount"].nunique() == 1 and g["amount"].iloc[0] > 0
        assert (g["pay_date"].max() - g["pay_date"].min()).days <= 90
    assert any(
        p.loc[_ids(r), "invoice_no"].nunique() > 1 for r in t[t.rule_id == "DUP_PAY"].itertuples()
    )
    for r in t[t.rule_id == "SPLIT_PO"].itertuples():
        g = p.loc[_ids(r)]
        assert 2 <= len(g) <= 4
        assert (g["amount"] > 0).all() and (g["amount"] < Decimal(5000)).all()
        assert g["amount"].sum() >= Decimal(5000)
        assert g["vendor_id"].nunique() == 1 and g["agency"].nunique() == 1
        assert (g["pay_date"].max() - g["pay_date"].min()).days <= 7
    for r in t[t.rule_id == "REVERSAL_NOT_FLAGGED"].itertuples():
        g = p.loc[_ids(r)]
        assert len(g) == 2
        assert g["vendor_id"].nunique() == 1
        assert g["invoice_no"].map(norm_invoice).nunique() == 1
        assert g["amount"].sum() == Decimal("0.00")


def test_vendor_employee_and_exclusion_truth():
    d = generate(7)
    p = d["payments"].set_index("payment_id")
    v = d["vendors"].set_index("vendor_id")
    e, x, t = d["employees"], d["exclusions"], d["truth"]
    emp_bank = set(e["bank_account"].dropna())
    emp_addr = set(e["address"].dropna().map(norm_text))
    emp_phone = set(e["phone"].dropna().map(norm_digits))
    for r in t[t.rule_id == "VEND_EMP"].itertuples():
        for vid in p.loc[_ids(r), "vendor_id"].unique():
            row = v.loc[vid]
            assert (
                row.bank_account in emp_bank
                or norm_text(row.address) in emp_addr
                or norm_digits(row.phone) in emp_phone
            )
    xt = set(x["tin"].dropna())
    for r in t[t.rule_id == "EXCL_MATCH"].itertuples():
        g = p.loc[_ids(r)]
        for vid in g["vendor_id"].unique():
            assert v.loc[vid, "tin"] in xt
        ex = x.set_index("tin")["excluded_on"]
        for vid, pd_ in zip(g["vendor_id"], g["pay_date"]):
            assert pd.Timestamp(ex[v.loc[vid, "tin"]]) < pd.Timestamp(pd_)


def test_nulls_present():
    d = generate(7)
    for col in ("tin", "bank_account", "address", "phone"):
        assert d["vendors"][col].isna().any()
    for col in ("bank_account", "address", "phone"):
        assert d["employees"][col].isna().any()


def test_exclusions_validate_without_key():
    d = generate(7)
    out = validate_frame(d["exclusions"], EXCLUSION_COLS)
    assert pd.api.types.is_datetime64_any_dtype(out["excluded_on"])


def test_csv_roundtrip_nulls_normalize_to_none(tmp_path):
    d = generate(7)
    d["vendors"].to_csv(tmp_path / "v.csv", index=False)
    v = pd.read_csv(tmp_path / "v.csv")
    assert v["address"].isna().any()
    assert v["address"].map(norm_text).isna().sum() == d["vendors"]["address"].isna().sum()
    assert v["phone"].map(norm_digits).isna().sum() == d["vendors"]["phone"].isna().sum()
    assert not (v["address"].map(norm_text) == "nan").any()


def test_synth_payments_flag():
    d = generate(7, n_payments=20000)
    assert len(d["payments"]) >= 20000


def test_synth_cli_payments_flag(tmp_path):
    from scripts.synth import main

    main(["--out", str(tmp_path), "--payments", "300"])
    assert len(pd.read_csv(tmp_path / "payments.csv")) < 5000


def test_generator_version_prefers_the_baked_commit(monkeypatch):
    from scripts import synth

    sha = "ab12cd34" + "e" * 32
    monkeypatch.setenv("APP_GIT_SHA", sha)
    monkeypatch.setattr(synth.subprocess, "run",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("git consulted")))
    assert synth._git_short_sha() == sha[:7]
    for bad in ("ABCDEF" + "0" * 34, "abc123", "x" * 40):
        monkeypatch.setenv("APP_GIT_SHA", bad)
        monkeypatch.setattr(synth.subprocess, "run",
                            lambda *a, **k: (_ for _ in ()).throw(OSError()))
        assert synth._git_short_sha() == "unknown"  # a malformed value is ignored
