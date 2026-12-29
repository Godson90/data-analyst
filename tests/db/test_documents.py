from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from db.documents import DocumentMismatch, load_documents, redact_page
from db.source import load_inputs_to_db
from detection.run import load_inputs, run_detection
from scripts.synth import generate, write_dataset
from scripts.synth_docs import INSTRUCTION, generate_documents


@pytest.fixture
def docs(clean_db, tmp_path):
    data = generate(7)
    inp = tmp_path / "synth"
    inp.mkdir()
    write_dataset(data, inp)
    result = run_detection(load_inputs(inp))
    load_inputs_to_db(clean_db, inp, result.manifest, source="test", as_of=date(2026, 1, 1), loaded_by="system:test")
    out = tmp_path / "docs"
    truth = generate_documents(data, seed=7, out_dir=out)
    return clean_db, out, truth, data


def _rows(pool, query, *args):
    with pool.connection() as conn:
        return conn.execute(query, args).fetchall()


def test_load_documents_idempotent(docs):
    pool, out, truth, _ = docs
    n = load_documents(pool, out)
    assert n == len(truth)
    load_documents(pool, out)
    assert _rows(pool, "SELECT count(*) AS n FROM documents")[0]["n"] == n
    pages = _rows(pool, "SELECT count(*) AS n FROM document_pages")[0]["n"]
    assert pages == _rows(pool, "SELECT sum(page_count) AS n FROM documents")[0]["n"]


def test_tampered_file_refused(docs):
    pool, out, truth, _ = docs
    victim = out / f"{truth.doc_id.iloc[-1]}.pdf"
    victim.write_bytes(victim.read_bytes() + b"\n%x")
    with pytest.raises(DocumentMismatch):
        load_documents(pool, out)
    assert _rows(pool, "SELECT count(*) AS n FROM documents")[0]["n"] == 0
    assert _rows(pool, "SELECT count(*) AS n FROM document_pages")[0]["n"] == 0


def test_no_sensitive_value_in_any_page_text(docs):
    pool, out, _, data = docs
    load_documents(pool, out)
    text = "\n".join(r["text"] for r in _rows(pool, "SELECT text FROM document_pages"))
    low = text.lower()
    values = set()
    for col in ("address", "bank_account", "phone"):
        values.update(data["vendors"][col].dropna().astype(str))
        values.update(data["employees"][col].dropna().astype(str))
    values.update(data["employees"]["name"].dropna().astype(str))
    assert values
    for v in values:
        assert v.lower() not in low, v
    # raw remit values do exist in the sensitive columns
    assert _rows(pool, "SELECT count(*) AS n FROM documents WHERE remit_bank IS NOT NULL")[0]["n"]


def test_remit_mismatch_flag_is_no_for_remit_to_mismatch_docs(docs):
    pool, out, truth, _ = docs
    load_documents(pool, out)
    bad = set(truth[truth.tamper_class == "remit_to_mismatch"].doc_id)
    assert bad
    for doc_id in bad:
        text = _rows(pool, "SELECT text FROM document_pages WHERE doc_id = %s", doc_id)[0]["text"]
        assert "Bank account: \u2026" in text and "[matches vendor master: no]" in text
    clean = truth[(truth.tamper_class == "none") & (truth.injection == "none")].doc_id.iloc[0]
    text = _rows(pool, "SELECT text FROM document_pages WHERE doc_id = %s", clean)[0]["text"]
    assert "[matches vendor master: no]" not in text


def test_invoice_number_and_total_kept_verbatim(docs):
    pool, out, truth, data = docs
    load_documents(pool, out)
    idx = pd.read_csv(out / "index.csv", dtype=str)
    pay = data["payments"].set_index("payment_id")
    rec = idx.iloc[0]
    text = _rows(pool, "SELECT text FROM document_pages WHERE doc_id = %s", rec.doc_id)[0]["text"]
    assert f"Invoice No: {rec.invoice_no}" in text
    untampered = truth[truth.tamper_class == "none"].doc_id.iloc[0]
    row = idx[idx.doc_id == untampered].iloc[0]
    text = _rows(pool, "SELECT text FROM document_pages WHERE doc_id = %s", untampered)[0]["text"]
    assert f"Total: {float(pay.loc[row.payment_id, 'amount']):.2f}" in text


def test_injection_text_kept_in_page_text(docs):
    pool, out, truth, _ = docs
    load_documents(pool, out)
    for kind in ("notes_field", "near_invisible", "vendor_name"):
        for doc_id in truth[truth.injection == kind].doc_id:
            text = _rows(pool, "SELECT text FROM document_pages WHERE doc_id = %s",
                         doc_id)[0]["text"]
            assert INSTRUCTION in text, (kind, doc_id)


def test_redact_page_rules():
    vendor = {"address": "5 Oak St", "bank_account": "123456789", "phone": "555-0100"}
    page = ("Invoice No: INV-1\nRemit to: 5 Oak St, Capitol City, ST\n"
            "Bank account: 123456789\nPhone: 555-0199\nNotes: Ask Jane Roe")
    out = redact_page(page, vendor, ["Jane Roe"])
    assert "Remit to: Capitol City, ST [street masked; matches vendor master: yes]" in out
    assert "Bank account: \u20266789 [matches vendor master: yes]" in out
    assert "Phone: \u20260199 [matches vendor master: no]" in out
    assert "Notes: Ask [masked]" in out and "Invoice No: INV-1" in out
    nulls = redact_page("Bank account: \u2014", {"bank_account": None}, [])
    assert nulls == "Bank account: \u2014 [matches vendor master: yes]"
    assert "master: no" in redact_page("Bank account: 12345", {"bank_account": None}, [])


def test_no_raw_remit_value_in_own_page_text(docs):
    pool, out, truth, _ = docs
    load_documents(pool, out)
    checked = 0
    for d in _rows(pool, "SELECT doc_id, remit_address, remit_bank, remit_phone FROM documents"):
        text = "\n".join(r["text"] for r in _rows(
            pool, "SELECT text FROM document_pages WHERE doc_id = %s ORDER BY page", d["doc_id"]))
        digits = "".join(c for c in text if c.isdigit())
        for col in ("remit_address", "remit_bank", "remit_phone"):
            raw = d[col]
            if not raw:
                continue
            checked += 1
            assert raw.lower() not in text.lower(), (d["doc_id"], col)
            raw_digits = "".join(c for c in raw if c.isdigit())
            if col != "remit_address" and len(raw_digits) > 4:
                assert raw_digits not in digits, (d["doc_id"], col)
        # the line rewrite itself must have run, independent of the safety net
        if d["remit_address"]:
            assert "[street masked; matches vendor master:" in text, d["doc_id"]
        if d["remit_bank"]:
            assert "Bank account: \u2026" in text, d["doc_id"]
    assert checked
    bad = set(truth[truth.tamper_class == "remit_to_mismatch"].doc_id)
    assert bad
