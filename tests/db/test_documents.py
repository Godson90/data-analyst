from __future__ import annotations

import hashlib
import zlib
from datetime import date

import pandas as pd
import pytest

from db.documents import (
    MAX_DOCUMENT_BYTES,
    DocumentMismatch,
    DocumentRefused,
    load_documents,
    pdf_refusal,
    redact_page,
)
from db.source import load_inputs_to_db
from detection.run import load_inputs, run_detection
from scripts.synth import generate
from scripts.synth_docs import INSTRUCTION, generate_documents
from tests.extracts import attested_dataset


@pytest.fixture
def docs(clean_db, tmp_path):
    data = generate(7)
    inp = tmp_path / "synth"
    inp.mkdir()
    attested_dataset(data, inp)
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


# --- intake rules (S8) --------------------------------------------------------------------


def _replace_doc(out, name, data: bytes, new_name: str | None = None):
    """Overwrite a document (optionally under a new name) and keep index.csv's sha in step."""
    idx = pd.read_csv(out / "index.csv", dtype=str, keep_default_na=False)
    row = idx.index[idx.file == name][0]
    target = new_name or name
    if new_name:
        (out / name).unlink()
        idx.loc[row, "file"] = new_name
    (out / target).write_bytes(data)
    idx.loc[row, "sha256"] = hashlib.sha256(data).hexdigest()
    idx.to_csv(out / "index.csv", index=False)


def _with_action(pdf: bytes, action: bytes) -> bytes:
    return pdf.replace(b"/Type /Catalog", b"/Type /Catalog " + action, 1)


def _flate_object(payload: bytes) -> bytes:
    body = zlib.compress(payload)
    return (b"\n99 0 obj\n<< /Filter /FlateDecode /Length %d >>\nstream\n" % len(body)
            + body + b"\nendstream\nendobj\n")


REFUSED = {
    "JavaScript": b"/OpenAction << /S /JavaScript /JS (app.alert(1)) >>",
    "JS": b"/AA << /O << /JS (x) >> >>",
    "Launch": b"/AA << /O << /S /Launch /F (cmd) >> >>",
    "EmbeddedFile": b"/Names << /EmbeddedFiles << /Names [] >> >> /Type /EmbeddedFile",
    "URI": b"/AA << /O << /S /URI /URI (http://example.test) >> >>",
    "OpenAction": b"/OpenAction [3 0 R /Fit]",
}


@pytest.mark.parametrize("name", sorted(REFUSED))
def test_each_refused_pdf_action_is_refused(docs, name):
    pool, out, truth, _ = docs
    victim = f"{truth.doc_id.iloc[0]}.pdf"
    _replace_doc(out, victim, _with_action((out / victim).read_bytes(), REFUSED[name]))
    with pytest.raises(DocumentRefused, match=victim):
        load_documents(pool, out)
    assert _rows(pool, "SELECT count(*) AS n FROM documents")[0]["n"] == 0
    assert _rows(pool, "SELECT count(*) AS n FROM audit_log WHERE action = 'document_loaded'"
                 )[0]["n"] == 0


def test_hex_escaped_name_is_still_refused():
    assert pdf_refusal(b"%PDF-1.4\n<< /S /J#61vaScript >>") is not None
    assert pdf_refusal(b"%PDF-1.4\n<< /U#52I (x) >>") is not None


def test_action_inside_a_compressed_stream_is_refused(docs):
    pool, out, truth, _ = docs
    victim = f"{truth.doc_id.iloc[0]}.pdf"
    data = (out / victim).read_bytes() + _flate_object(b"<< /S /URI /URI (http://x) >>")
    assert b"/URI" not in data  # invisible to a plain byte search
    _replace_doc(out, victim, data)
    with pytest.raises(DocumentRefused, match="/URI"):
        load_documents(pool, out)


def test_uninspectable_pdfs_are_refused():
    base = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n"
    assert pdf_refusal(base + b"2 0 obj\n<< /Filter /LZWDecode >>\nstream\nabc\nendstream\n")
    assert pdf_refusal(base + b"2 0 obj\n<< /Filter /FlateDecode >>\nstream\nnot zlib\nendstream\n")
    assert pdf_refusal(base + b"2 0 obj\n<< /Length 3 >>\nstream\nabc")  # never terminated
    assert pdf_refusal(base + b"trailer << /Encrypt 5 0 R >>")
    assert pdf_refusal(b"just some text") == "not a PDF file"
    assert pdf_refusal(base) is None


def test_flate_bomb_is_refused(monkeypatch):
    import db.documents as d

    monkeypatch.setattr(d, "MAX_INFLATED_BYTES", 1000)
    data = b"%PDF-1.4\n1 0 obj\n<< /Filter /FlateDecode >>\nstream\n" + zlib.compress(
        b"0" * 100_000) + b"\nendstream\n"
    assert pdf_refusal(data) == "stream too large to inspect"


def test_non_pdf_extension_refused(docs):
    pool, out, truth, _ = docs
    victim = f"{truth.doc_id.iloc[0]}.pdf"
    _replace_doc(out, victim, (out / victim).read_bytes(), new_name="invoice.txt")
    with pytest.raises(DocumentRefused, match="only .pdf"):
        load_documents(pool, out)
    assert _rows(pool, "SELECT count(*) AS n FROM documents")[0]["n"] == 0


def test_oversize_document_refused_and_limit_is_ten_mb(docs):
    assert MAX_DOCUMENT_BYTES == 10 * 1024 * 1024
    pool, out, truth, _ = docs
    victim = f"{truth.doc_id.iloc[0]}.pdf"
    data = (out / victim).read_bytes()
    pad = b"\n%" + b"x" * (MAX_DOCUMENT_BYTES - len(data) - 2)
    _replace_doc(out, victim, data + pad)  # exactly 10 MB: accepted
    assert load_documents(pool, out) == len(truth)
    _replace_doc(out, victim, data + pad + b"x")  # one byte over
    with pytest.raises(DocumentRefused, match="larger than 10 MB"):
        load_documents(pool, out)


def test_path_outside_documents_dir_refused(docs):
    pool, out, _truth, _ = docs
    idx = pd.read_csv(out / "index.csv", dtype=str, keep_default_na=False)
    idx.loc[0, "file"] = "../elsewhere.pdf"
    idx.to_csv(out / "index.csv", index=False)
    with pytest.raises(DocumentRefused, match="outside"):
        load_documents(pool, out)


def test_one_document_loaded_audit_record_per_document_with_sha_only(docs):
    pool, out, truth, _ = docs
    n = load_documents(pool, out)
    rows = _rows(pool, "SELECT actor, target, detail FROM audit_log"
                 " WHERE action = 'document_loaded' ORDER BY seq")
    assert len(rows) == n == len(truth)
    idx = pd.read_csv(out / "index.csv", dtype=str).set_index("doc_id")
    for r in rows:
        doc_id = r["target"].removeprefix("document:")
        assert r["detail"] == {"outcome": 200, "doc_id": doc_id,
                               "sha256": idx.loc[doc_id, "sha256"]}
        assert r["actor"] == "system:dev-loader"
    # the chain stays intact with these records in it
    from api.audit import AuditLog

    assert AuditLog(pool).verify()[0]


def test_generated_synthetic_pdfs_pass_intake(docs):
    _, out, _, _ = docs
    for p in sorted(out.glob("*.pdf")):
        assert pdf_refusal(p.read_bytes()) is None, p.name
