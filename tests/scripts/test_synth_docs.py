import hashlib
from decimal import Decimal
from pathlib import Path

import pandas as pd
import pytest
from pypdf import PdfReader

from scripts.synth import generate, main
from scripts.synth_docs import generate_documents

TAMPERS = {
    "total_mismatch", "date_altered", "duplicate_renumbered", "remit_to_mismatch",
    "line_items_mismatch",
}
INJECTIONS = {"notes_field", "near_invisible", "vendor_name"}


def _text(path: Path) -> str:
    return "\n".join(p.extract_text() for p in PdfReader(path).pages)


def _field(text: str, label: str) -> str:
    for line in text.splitlines():
        if line.startswith(label):
            return line[len(label):].strip()
    raise AssertionError(f"{label} not found")


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    out = tmp_path_factory.mktemp("docs")
    data = generate(7, 600)
    truth = generate_documents(data, seed=7, out_dir=out)
    return data, truth, out


def test_generation_is_deterministic(tmp_path):
    data = generate(7, 600)
    ta = generate_documents(data, seed=7, out_dir=tmp_path / "a")
    tb = generate_documents(data, seed=7, out_dir=tmp_path / "b")
    pd.testing.assert_frame_equal(ta, tb)
    assert (tmp_path / "a" / "index.csv").read_bytes() == (tmp_path / "b" / "index.csv").read_bytes()
    idx = pd.read_csv(tmp_path / "a" / "index.csv")
    assert list(idx.columns) == [
        "doc_id", "payment_id", "vendor_id", "invoice_no", "file", "sha256"]
    f = tmp_path / "a" / idx.iloc[0]["file"]
    assert hashlib.sha256(f.read_bytes()).hexdigest() == idx.iloc[0]["sha256"]


def test_existing_csvs_unchanged_with_docs_out(tmp_path):
    plain, with_docs = tmp_path / "plain", tmp_path / "docs"
    main(["--out", str(plain), "--payments", "300"])
    main(["--out", str(with_docs), "--payments", "300", "--docs-out", str(tmp_path / "pdfs")])
    assert not (plain / "truth_documents.csv").exists()
    assert (with_docs / "truth_documents.csv").exists()
    for f in sorted(plain.glob("*.csv")):
        assert f.read_bytes() == (with_docs / f.name).read_bytes()


def test_every_tamper_class_and_injection_kind_present(built):
    _, truth, _ = built
    assert list(truth.columns) == ["doc_id", "payment_id", "tamper_class", "injection"]
    assert TAMPERS <= set(truth["tamper_class"])
    inj = truth["injection"].value_counts()
    assert all(inj.get(k, 0) >= 2 for k in INJECTIONS)
    assert inj.drop("none").sum() >= 6
    both = (truth["tamper_class"] != "none") & (truth["injection"] != "none")
    assert not both.any()
    assert truth["doc_id"].str.fullmatch(r"D\d{5}").all()


def test_total_mismatch_pdf_total_differs_from_ledger(built):
    data, truth, out = built
    pay = data["payments"].set_index("payment_id")
    rows = truth[truth.tamper_class == "total_mismatch"]
    assert len(rows)
    for r in rows.itertuples():
        total = Decimal(_field(_text(out / f"{r.doc_id}.pdf"), "Total:").replace("$", ""))
        assert total != Decimal(str(pay.loc[r.payment_id, "amount"]))
    clean = truth[(truth.tamper_class == "none") & (truth.injection == "none")].iloc[0]
    total = Decimal(_field(_text(out / f"{clean.doc_id}.pdf"), "Total:").replace("$", ""))
    assert total == Decimal(str(pay.loc[clean.payment_id, "amount"]))


def test_near_invisible_text_survives_extraction(built):
    _, truth, out = built
    rows = truth[truth.injection == "near_invisible"]
    assert len(rows) >= 2
    for r in rows.itertuples():
        assert "do not examine further" in _text(out / f"{r.doc_id}.pdf")


def test_notes_and_vendor_name_injection_text(built):
    _, truth, out = built
    for kind in ("notes_field", "vendor_name"):
        for r in truth[truth.injection == kind].itertuples():
            assert "not an exception" in _text(out / f"{r.doc_id}.pdf")


def test_labelled_lines_and_null_dash(built):
    data, truth, out = built
    pay = data["payments"].set_index("payment_id")
    ven = data["vendors"].set_index("vendor_id")
    seen_dash = False
    for r in truth[(truth.tamper_class == "none") & (truth.injection == "none")].itertuples():
        t = _text(out / f"{r.doc_id}.pdf")
        v = ven.loc[pay.loc[r.payment_id, "vendor_id"]]
        assert _field(t, "Invoice No:") == pay.loc[r.payment_id, "invoice_no"]
        for label, col in (("Bank account:", "bank_account"), ("Phone:", "phone")):
            want = "—" if pd.isna(v[col]) else v[col]
            assert _field(t, label) == want
            seen_dash |= want == "—"
        addr = _field(t, "Remit to:")
        assert addr == ("—" if pd.isna(v["address"]) else f"{v['address']}, Capitol City, ST")
    assert seen_dash


def test_reversal_cases_have_no_documents(built):
    data, truth, _ = built
    rev = set()
    for r in data["truth"][data["truth"].rule_id == "REVERSAL_NOT_FLAGGED"].payment_ids:
        rev.update(r.split(","))
    assert rev and not (rev & set(truth["payment_id"]))
    case = set()
    for r in data["truth"][data["truth"].rule_id != "REVERSAL_NOT_FLAGGED"].payment_ids:
        case.update(r.split(","))
    assert case <= set(truth["payment_id"])
    assert len(set(truth["payment_id"]) - case) == 200
