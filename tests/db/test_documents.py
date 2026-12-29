from __future__ import annotations

import hashlib
import json
import zlib
from datetime import date

import pandas as pd
import pytest

from common.attestation import AttestationError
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
from scripts.synth import attest_outputs, generate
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
    attest_outputs(inp, out)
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
    _reattest(out)  # past the attestation gate: the index sha256 still catches it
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
    _reattest(out)


def _reattest(out):
    """Record the directory's current hashes in its attestation without re-running the scan,
    so a test reaches the load-time intake rules rather than the attestation gate."""
    path = out / "attestation.json"
    att = json.loads(path.read_text())
    att["docs_sha256"] = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                          for p in out.iterdir() if p.is_file() and p.name != "attestation.json"}
    path.write_text(json.dumps(att))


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
    stream = b"2 0 obj\n<< /Filter %b /Length 3 >>\nstream\nabc\nendstream\nendobj\n"
    assert pdf_refusal(base + stream % b"/LZWDecode")
    assert pdf_refusal(base + stream % b"/FlateDecode")  # not zlib data
    assert pdf_refusal(base + b"2 0 obj\n<< /Length 3 >>\nstream\nabc")  # never terminated
    assert pdf_refusal(base + b"2 0 obj\n<< >>\nstream\nabc\nendstream\nendobj\n")  # no length
    assert pdf_refusal(base + b"stray bytes")
    assert pdf_refusal(base + b"trailer << /Encrypt 5 0 R >>")
    assert pdf_refusal(base + b"trailer << /XRefStm 5 >>")
    assert pdf_refusal(b"just some text") == "not a PDF file"
    assert pdf_refusal(base) is None


def test_flate_bomb_is_refused(monkeypatch):
    import db.pdf_intake as d

    monkeypatch.setattr(d, "MAX_INFLATED_BYTES", 1000)
    assert pdf_refusal(_mini(_stream(zlib.compress(b"0" * 100_000), b"/Filter /FlateDecode"))
                       ) == "stream too large to inspect"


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
    _reattest(out)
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


# --- strict scan: each known evasion is refused (R11) ---------------------------------------

PAYLOAD = b"<< /S /JavaScript /JS (app.alert(1)) >>"


def _stream(body: bytes, extra: bytes = b"", length: int | None = None) -> bytes:
    n = len(body) if length is None else length
    return (b"7 0 obj\n<< " + extra + b" /Length %d >>\nstream\n" % n + body
            + b"\nendstream\nendobj\n")


def _mini(*objs: bytes) -> bytes:
    return (b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n" + b"".join(objs)
            + b"trailer\n<< /Root 1 0 R >>\n%%EOF\n")


def test_mini_pdf_baseline_passes():
    assert pdf_refusal(_mini()) is None
    assert pdf_refusal(_mini(_stream(b"BT /F1 12 Tf (hello) Tj ET"))) is None
    flate = zlib.compress(b"BT (hello) Tj ET")
    assert pdf_refusal(_mini(_stream(flate, b"/Filter /FlateDecode"))) is None


def test_payload_is_found_when_plainly_compressed():
    assert "refused PDF name" in pdf_refusal(_mini(_stream(zlib.compress(PAYLOAD),
                                                     b"/Filter /FlateDecode")))


def test_evasion_filter_chain_refused():
    body = zlib.compress(zlib.compress(PAYLOAD))
    assert pdf_refusal(_mini(_stream(body, b"/Filter [/FlateDecode /FlateDecode]")))


def test_evasion_obj_text_in_stream_dictionary_refused():
    body = zlib.compress(PAYLOAD)
    assert pdf_refusal(_mini(_stream(body, b"/Filter /FlateDecode /obj 1")))
    assert pdf_refusal(_mini(_stream(body, b"/obj 1 /Filter /FlateDecode")))


def test_evasion_indirect_filter_refused():
    body = zlib.compress(PAYLOAD)
    assert pdf_refusal(_mini(b"3 0 obj\n/FlateDecode\nendobj\n",
                             _stream(body, b"/Filter 3 0 R")))


def test_evasion_endstream_inside_stored_block_refused():
    c = zlib.compressobj(0)  # stored blocks: the literal bytes survive in the file
    body = c.compress(b"endstream\n") + c.compress(PAYLOAD) + c.flush()
    assert b"endstream" in body
    # right /Length: the whole stream is inflated and the name found
    assert "refused PDF name" in pdf_refusal(_mini(_stream(body, b"/Filter /FlateDecode")))
    # /Length cut at the literal: refused because endstream does not follow it
    cut = body.index(b"endstream")
    assert pdf_refusal(_mini(_stream(body, b"/Filter /FlateDecode", length=cut)))


def test_evasion_predictor_refused():
    # a PNG "Up" predictor with a row width that splits the name across rows
    row = b"\x02" + PAYLOAD[:6]
    rest = b"\x02" + PAYLOAD[6:12]
    body = zlib.compress(row + rest)
    assert pdf_refusal(_mini(_stream(
        body, b"/Filter /FlateDecode /DecodeParms << /Predictor 12 /Columns 6 >>")))


def test_truncated_or_trailing_compressed_data_refused():
    whole = zlib.compress(b"BT (x) Tj ET" * 50)
    assert pdf_refusal(_mini(_stream(whole[:-6], b"/Filter /FlateDecode")))  # no eof
    assert pdf_refusal(_mini(_stream(whole + b"junk", b"/Filter /FlateDecode")))  # unused data


def test_indirect_length_and_unparsed_regions_refused():
    assert pdf_refusal(_mini(b"7 0 obj\n<< /Length 8 0 R >>\nstream\nabc\nendstream\nendobj\n"))
    assert pdf_refusal(_mini() + b"junk after eof")
    assert pdf_refusal(_mini(b"7 0 obj\n<< /A 1 /A 2 >>\nendobj\n"))  # repeated key


def test_hex_escaped_and_commented_names_refused():
    assert pdf_refusal(_mini(b"7 0 obj\n<< /S /J#61vaScript >>\nendobj\n"))
    assert pdf_refusal(_mini(b"7 0 obj\n<< /S /#55RI >>\nendobj\n"))
    assert pdf_refusal(_mini(b"% /OpenAction\n"))
    assert pdf_refusal(_mini(b"7 0 obj\n<< /S /javascript >>\nendobj\n")) is None  # case-sensitive


def test_object_stream_content_is_scanned():
    inner = b"8 0 << /A /URI >>"
    body = zlib.compress(inner)
    objstm = _stream(body, b"/Type /ObjStm /N 1 /First 4 /Filter /FlateDecode")
    assert "URI" in pdf_refusal(_mini(objstm))
    ok = zlib.compress(b"8 0 << /A /B >>")
    assert pdf_refusal(_mini(_stream(
        ok, b"/Type /ObjStm /N 1 /First 4 /Filter /FlateDecode"))) is None
    assert pdf_refusal(_mini(_stream(
        zlib.compress(b"8 0 << /A /B >> trailing"),
        b"/Type /ObjStm /N 1 /First 4 /Filter /FlateDecode")))


def test_export_pdf_writer_output_passes():
    from scripts.pdf_writer import TextPdf

    pdf = TextPdf()
    pdf.add_page()
    pdf.text(40, 700, 12, (0, 0, 0), "Workpaper (draft) \\ line")
    pdf.add_page()
    assert pdf_refusal(pdf.to_bytes()) is None


# --- documents are tied to the attestation at load (S3) ------------------------------------


def _count_documents(pool):
    return _rows(pool, "SELECT count(*) AS n FROM documents")[0]["n"]


def test_load_refuses_without_attestation(docs):
    pool, out, _, _ = docs
    (out / "attestation.json").unlink()
    with pytest.raises(AttestationError, match="no synthetic-data attestation"):
        load_documents(pool, out)
    assert _count_documents(pool) == 0


def test_load_refuses_failed_attestation(docs):
    pool, out, _, _ = docs
    att = json.loads((out / "attestation.json").read_text())
    att["passed"] = False
    (out / "attestation.json").write_text(json.dumps(att))
    with pytest.raises(AttestationError, match="did not pass"):
        load_documents(pool, out)


def test_load_refuses_tampered_document(docs):
    pool, out, truth, _ = docs
    victim = out / f"{truth.doc_id.iloc[0]}.pdf"
    victim.write_bytes(victim.read_bytes() + b"\n%x")
    with pytest.raises(AttestationError, match="does not match the attestation"):
        load_documents(pool, out)
    assert _count_documents(pool) == 0


def test_load_refuses_extra_document(docs):
    pool, out, truth, _ = docs
    (out / "D99999.pdf").write_bytes((out / f"{truth.doc_id.iloc[0]}.pdf").read_bytes())
    with pytest.raises(AttestationError, match="D99999.pdf is not covered"):
        load_documents(pool, out)
    assert _count_documents(pool) == 0


def test_load_refuses_missing_document(docs):
    pool, out, truth, _ = docs
    (out / f"{truth.doc_id.iloc[0]}.pdf").unlink()
    with pytest.raises(AttestationError, match="missing"):
        load_documents(pool, out)
