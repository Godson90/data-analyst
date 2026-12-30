from __future__ import annotations

import hashlib
import json
import re
import struct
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
from db.pdf_intake import REFUSED_PDF_NAMES as REFUSED_NAMES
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
    victim.write_bytes(victim.read_bytes() + b"\n\n")  # still a valid PDF, but not the attested bytes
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
    stream = b"2 0 obj\n<< /Filter %b /Length 3 >>\nstream\nabc\nendstream\nendobj\n"
    assert pdf_refusal(_mini(stream % b"/LZWDecode")) == "stream with a filter that cannot be inspected"
    assert "inflated" in pdf_refusal(_mini(stream % b"/FlateDecode"))  # not zlib data
    assert pdf_refusal(_mini(b"2 0 obj\n<< /Length 3 >>\nstream\nabc"))  # never terminated
    nolen = b"2 0 obj\n<< >>\nstream\nabc\nendstream\nendobj\n"
    assert pdf_refusal(_mini(nolen)) == "stream without a direct /Length"
    assert pdf_refusal(_mini(b"stray bytes"))
    assert "Encrypt" in pdf_refusal(_mini(b"2 0 obj\n<< /Encrypt 5 0 R >>\nendobj\n"))
    assert "XRefStm" in pdf_refusal(_mini(b"2 0 obj\n<< /XRefStm 5 >>\nendobj\n"))
    assert pdf_refusal(b"just some text") == "not a PDF file"
    assert pdf_refusal(_mini()) is None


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
    pad = b" " * (MAX_DOCUMENT_BYTES - len(data))  # whitespace after %%EOF is allowed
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
    """A small, valid PDF (classic xref) holding the catalog plus ``objs``; chunks that are not
    ``N 0 obj`` objects (comments, junk) are included without an xref entry."""
    import re as _re

    out = b"%PDF-1.4\n"
    entries = []
    for chunk in (b"1 0 obj\n<< /Type /Catalog >>\nendobj\n", *objs):
        m = _re.match(rb"(\d+) 0 obj", chunk)
        if m:
            entries.append((int(m.group(1)), len(out)))
        out += chunk
    xref = len(out)
    out += b"xref\n0 1\n0000000000 65535 f \n"
    for num, off in sorted(set(entries)):
        out += b"%d 1\n%010d 00000 n \n" % (num, off)
    size = max(n for n, _ in entries) + 1
    return out + b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (size, xref)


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


# --- R12: offset attacks and raw-byte scan (re-review of C1) --------------------------------

ACTION = b"<< /Type /Action /S /JavaScript /JS (app.alert\\(1\\)) >>"
_CATALOG = b"1 0 obj\n<< /Type /Catalog /Pages 4 0 R >>\nendobj\n"
_PAGES = b"4 0 obj\n<< /Type /Pages /Kids [6 0 R] /Count 1 >>\nendobj\n"
_PAGE = (b"6 0 obj\n<< /Type /Page /Parent 4 0 R /MediaBox [0 0 612 792]"
         b" /AA << /O 3 0 R >> >>\nendobj\n")  # object 3 is the page's additional action


def _offset_pdf(container: bytes, marker: bytes) -> bytes:
    """A classic-xref PDF whose entry for object 3 points at ``marker`` inside object 2's
    bytes (a string or a stream body that a linear parse does not read as an object)."""
    out = b"%PDF-1.4\n"
    off1 = len(out)
    out += _CATALOG
    off4 = len(out)
    out += _PAGES
    off6 = len(out)
    out += _PAGE
    off2 = len(out)
    out += container
    off3 = out.index(marker, off2)
    xref = len(out)
    out += b"xref\n0 7\n0000000000 65535 f \n"
    for o in (off1, off2, off3, off4, 0, off6):
        out += b"%010d 00000 n \n" % o
    return out + b"trailer\n<< /Size 7 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % xref


def _objstm_offset_pdf() -> bytes:
    """An ObjStm whose header offset points one byte into a string member, with a cross-
    reference stream mapping object 3 to it."""
    hdr = b"3 1 "
    body = zlib.compress(hdr + b"(" + ACTION + b")")
    out = b"%PDF-1.5\n"
    off1 = len(out)
    out += _CATALOG
    off4 = len(out)
    out += _PAGES
    off6 = len(out)
    out += _PAGE
    off2 = len(out)
    out += (b"2 0 obj\n<< /Type /ObjStm /N 1 /First %d /Filter /FlateDecode /Length %d >>\n"
            b"stream\n" % (len(hdr), len(body)) + body + b"\nendstream\nendobj\n")
    off5 = len(out)
    rows = [(0, 0, 65535), (1, off1, 0), (1, off2, 0), (2, 2, 0), (1, off4, 0), (1, off5, 0),
            (1, off6, 0)]
    xs = zlib.compress(b"".join(struct.pack(">BIH", *r) for r in rows))
    out += (b"5 0 obj\n<< /Type /XRef /Size 7 /W [1 4 2] /Root 1 0 R /Filter /FlateDecode"
            b" /Length %d >>\nstream\n" % len(xs) + xs + b"\nendstream\nendobj\n")
    return out + b"startxref\n%d\n%%%%EOF\n" % off5


HIDDEN = b"3 0 obj " + ACTION + b" endobj"
OFFSET_ATTACKS = {
    "literal string": _offset_pdf(b"2 0 obj\n(" + HIDDEN + b")\nendobj\n", b"3 0 obj"),
    "xref-typed stream body": _offset_pdf(
        b"2 0 obj\n<< /Type /XRef /Length %d >>\nstream\n" % len(HIDDEN) + HIDDEN
        + b"\nendstream\nendobj\n", b"3 0 obj"),
    "objstm header offset": _objstm_offset_pdf(),
}


@pytest.mark.parametrize("name", sorted(OFFSET_ATTACKS))
def test_offset_attacks_are_refused(name):
    assert pdf_refusal(OFFSET_ATTACKS[name])


def test_offset_attacks_are_refused_by_the_offset_check_alone(monkeypatch):
    """The raw-byte name scan and the offset checks each stop these on their own."""
    import db.pdf_intake as d

    monkeypatch.setattr(d._Scan, "note_names", lambda self, data: None)  # no name scan at all
    for name, pdf in OFFSET_ATTACKS.items():
        assert pdf_refusal(pdf), name
    monkeypatch.undo()
    monkeypatch.setattr(d, "_check_offsets", lambda scan: None)  # no offset checks at all
    monkeypatch.setattr(d, "_STRUCT", re.compile(rb"(?!)"))  # nor the stream-structure check
    for name, pdf in OFFSET_ATTACKS.items():
        # the ObjStm header offset is also checked while parsing, so it is refused either way
        assert pdf_refusal(pdf), name
        if name != "objstm header offset":
            assert "refused PDF name" in pdf_refusal(pdf), name


def test_name_in_a_string_or_decoded_xref_body_is_refused():
    assert "refused PDF name" in pdf_refusal(_mini(b"7 0 obj\n(/JavaScript)\nendobj\n"))
    body = zlib.compress(b"\x01\x00\x00\x00\x00 /URI ")
    assert pdf_refusal(_mini(_stream(body, b"/Type /XRef /Filter /FlateDecode")))
    assert "refused PDF name" in pdf_refusal(_mini(b"7 0 obj\n<< /S /J#61vaScript >>\nendobj\n"))


def test_bad_offsets_are_refused():
    good = _offset_pdf(b"2 0 obj\n<< /A /B >>\nendobj\n", b"2 0 obj")
    assert pdf_refusal(good) is not None  # entry 3 does not land on an object 3
    base = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n"

    def table(off: int, startxref: int | None = None, prev: str = "") -> bytes:
        x = len(base)
        return (base + b"xref\n0 2\n0000000000 65535 f \n%010d 00000 n \n" % off
                + b"trailer\n<< /Size 2 /Root 1 0 R %b>>\nstartxref\n%d\n%%%%EOF\n"
                % (prev.encode(), x if startxref is None else startxref))

    assert pdf_refusal(table(9)) is None  # exact entry, exact startxref
    assert pdf_refusal(table(10))  # entry off by one
    assert pdf_refusal(table(9, startxref=5))  # startxref not on the xref section
    assert pdf_refusal(table(9, prev="/Prev 5 "))  # /Prev not on a section
    assert pdf_refusal(table(9, prev="/Prev 3 0 R "))  # /Prev not a direct integer


def test_valid_xref_stream_and_object_stream_pass():
    members = b"3 0 << /Type /Action /S /Named >>"
    inner = b"3 0 "
    os_body = zlib.compress(inner + b"<< /Type /Action /S /Named >>")
    out = b"%PDF-1.5\n"
    off1 = len(out)
    out += _CATALOG
    off2 = len(out)
    out += (b"2 0 obj\n<< /Type /ObjStm /N 1 /First %d /Filter /FlateDecode /Length %d >>\n"
            b"stream\n" % (len(inner), len(os_body)) + os_body + b"\nendstream\nendobj\n")
    off5 = len(out)
    rows = [(0, 0, 65535), (1, off1, 0), (1, off2, 0), (2, 2, 0), (0, 0, 0), (1, off5, 0)]
    xs = zlib.compress(b"".join(struct.pack(">BIH", *r) for r in rows))
    out += (b"5 0 obj\n<< /Type /XRef /Size 6 /W [1 4 2] /Root 1 0 R /Filter /FlateDecode"
            b" /Length %d >>\nstream\n" % len(xs) + xs + b"\nendstream\nendobj\n")
    out += b"startxref\n%d\n%%%%EOF\n" % off5
    assert members and pdf_refusal(out) is None
    # the same file with entry 3 claiming the wrong member number is refused
    bad_rows = rows[:3] + [(2, 2, 1)] + rows[4:]
    xs2 = zlib.compress(b"".join(struct.pack(">BIH", *r) for r in bad_rows))
    bad = out.replace(xs, xs2).replace(b"/Length %d >>\nstream\n" % len(xs),
                                       b"/Length %d >>\nstream\n" % len(xs2))
    assert pdf_refusal(bad)


NEW_REFUSED = {
    "AA": b"/AA << /O << /S /Named >> >>",  # additional actions
    "SubmitForm": b"/A << /S /SubmitForm /F (x) >>",
    "ImportData": b"/A << /S /ImportData >>",
    "GoToR": b"/A << /S /GoToR /D [0 /Fit] >>",
    "GoToE": b"/A << /S /GoToE /D [0 /Fit] >>",
    "RichMedia": b"/Subtype /RichMedia",
    "XFA": b"/AcroForm << /XFA [] >>",
}


@pytest.mark.parametrize("name", sorted(NEW_REFUSED))
def test_each_added_refused_name_is_refused(name):
    pdf = _mini(b"7 0 obj\n<< " + NEW_REFUSED[name] + b" >>\nendobj\n")
    assert f"/{name}" in pdf_refusal(pdf)
    assert name in REFUSED_NAMES


def test_generator_and_writer_output_use_no_refused_name(docs):
    _, out, _, _ = docs
    for p in out.glob("*.pdf"):
        assert pdf_refusal(p.read_bytes()) is None, p.name


# --- R13: reader-view check, authoritative startxref, no file inside a stream ---------------


def _objstm_blob(members):
    hdr, body = b"", b""
    for num, txt in members:
        hdr += b"%d %d " % (num, len(body))
        body += txt + b" "
    return zlib.compress(hdr + body, 9), len(hdr)


def _hidden_startxref_pdf(with_real_xref: bool) -> bytes:
    """A complete hidden cross-reference structure (Flate /XRef plus Flate /ObjStm carrying a
    /JavaScript /OpenAction catalog, then its own startxref and %%EOF) inside an unfiltered
    stream body; a reader that takes the last startxref in the file follows it."""
    out = b"%PDF-1.5\n"
    v1 = len(out)
    out += b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
    v2 = len(out)
    out += b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n"
    v3 = len(out)
    out += b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] >>\nendobj\n"
    if with_real_xref:
        x = len(out)
        out += b"xref\n0 4\n0000000000 65535 f \n" + b"".join(
            b"%010d 00000 n \n" % o for o in (v1, v2, v3))
        out += b"trailer\n<< /Size 4 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % x
    osb, first = _objstm_blob([
        (21, b"<< /Type /Catalog /Pages 22 0 R /OpenAction 24 0 R >>"),
        (22, b"<< /Type /Pages /Kids [23 0 R] /Count 1 >>"),
        (23, b"<< /Type /Page /Parent 22 0 R /MediaBox [0 0 612 792] >>"),
        (24, b"<< /Type /Action /S /JavaScript /JS (app.alert\\(1\\)) >>")])
    head = b"9 0 obj\n<< /Length %d >>\nstream\n"
    cstart = len(out) + len(head % 0)
    for _ in range(3):
        o11 = cstart
        hidden = (b"11 0 obj\n<< /Type /ObjStm /N 4 /First %d /Filter /FlateDecode /Length %d >>"
                  b"\nstream\n" % (first, len(osb)) + osb + b"\nendstream\nendobj\n")
        o12 = cstart + len(hidden)
        rows = ([(0, 0, 65535)] + [(0, 0, 0)] * 10 + [(1, o11, 0), (1, o12, 0)]
                + [(0, 0, 0)] * 8 + [(2, 11, i) for i in range(4)])
        xs = zlib.compress(b"".join(struct.pack(">BIH", *r) for r in rows), 9)
        hidden += (b"12 0 obj\n<< /Type /XRef /Size 25 /W [1 4 2] /Root 21 0 R /Filter"
                   b" /FlateDecode /Length %d >>\nstream\n" % len(xs) + xs
                   + b"\nendstream\nendobj\n")
        hidden += b"startxref\n%d\n%%%%EOF\n" % o12
        h = head % len(hidden)
        if len(out) + len(h) == cstart:
            break
        cstart = len(out) + len(h)
    return out + h + hidden + b"endstream\nendobj\n"


@pytest.mark.parametrize("real", [False, True])
def test_hidden_startxref_inside_a_stream_is_refused(real):
    pdf = _hidden_startxref_pdf(real)
    assert b"JavaScript" not in pdf  # nothing for a plain byte search to find
    assert pdf_refusal(pdf)


def test_hidden_startxref_is_refused_by_each_check_alone(monkeypatch):
    import db.pdf_intake as d

    pdf = _hidden_startxref_pdf(True)
    monkeypatch.setattr(d, "_STRUCT", re.compile(rb"(?!)"))
    assert pdf_refusal(pdf)  # without the stream-structure rule the tail/reader checks stop it
    monkeypatch.setattr(d, "_check_tail", lambda scan, data: None)
    assert pdf_refusal(pdf)  # and the reader-view comparison alone also stops it


@pytest.mark.parametrize("word", [b"startxref", b"%%EOF", b"xref", b"trailer", b"12 0 obj"])
def test_structure_keywords_inside_a_stream_are_refused(word):
    assert pdf_refusal(_mini(_stream(b"BT (hi) Tj ET " + word + b" 5", b""))) == (
        "stream body containing file structure")
    assert pdf_refusal(_mini(_stream(zlib.compress(b"ET " + word), b"/Filter /FlateDecode")))


def test_structure_words_need_a_token_boundary_and_plain_text_passes():
    assert pdf_refusal(_mini(_stream(b"BT (xrefs and trailers) Tj ET", b""))) is None


def test_the_last_startxref_must_be_the_parsed_one_and_end_the_file():
    good = _mini()
    assert pdf_refusal(good) is None
    assert pdf_refusal(good + b"\n") is None  # whitespace may follow %%EOF
    assert pdf_refusal(good + b"% startxref 5\n")  # anything else may not
    assert pdf_refusal(good + b"startxref\n9\n%%EOF\n")  # a later one the parser sees must land
    assert pdf_refusal(good.replace(b"startxref", b"startxrfe"))  # none at all
    # a startxref the parser did not read as structure (inside a comment)
    first, rest = good.split(b"startxref", 1)
    assert pdf_refusal(first + b"% startxref" + rest)


def _parsed(pdf):
    import db.pdf_intake as d

    scan = d._Scan()
    d._Parser(pdf, scan).document()
    return d, scan


def test_reader_view_agrees_with_the_parser_on_valid_files():
    d, scan = _parsed(_mini(_stream(b"BT (hi) Tj ET", b"")))
    d._check_reader_view(_mini(_stream(b"BT (hi) Tj ET", b"")), scan)


def test_reader_view_refuses_an_object_the_parser_did_not_parse():
    d, scan = _parsed(_mini())
    scan.objects.clear()
    with pytest.raises(d._Refuse, match="did not parse"):
        d._check_reader_view(_mini(), scan)


def test_reader_view_finds_refused_names_in_resolved_objects():
    pdf = _mini(b"7 0 obj\n<< /S /OpenAction /X [/URI] >>\nendobj\n",
                b"8 0 obj\n<< /JS (x) >>\nendobj\n")
    d, scan = _parsed(pdf)
    with pytest.raises(d._Refuse, match="refused PDF name"):
        d._check_reader_view(pdf, scan)  # independent of the parser's own name set


def test_reader_view_refuses_reader_errors_warnings_and_oversize(monkeypatch):
    import logging

    import pypdf

    d, scan = _parsed(_mini())
    real = pypdf.PdfReader

    def boom(*a, **k):
        raise pypdf.errors.PdfReadError("broken")

    monkeypatch.setattr(pypdf, "PdfReader", boom)
    with pytest.raises(d._Refuse, match="could not read"):
        d._check_reader_view(_mini(), scan)

    def noisy(*a, **k):
        logging.getLogger("pypdf").warning("odd")
        return real(*a, **k)

    monkeypatch.setattr(pypdf, "PdfReader", noisy)
    with pytest.raises(d._Refuse, match="reported a problem"):
        d._check_reader_view(_mini(), scan)
    monkeypatch.setattr(pypdf, "PdfReader", real)
    monkeypatch.setattr(d, "MAX_WALK_OBJECTS", 1)
    with pytest.raises(d._Refuse, match="too many objects"):
        d._check_reader_view(_mini(), scan)


def test_generator_and_writer_pdfs_pass_every_check(docs):
    _, out, _, _ = docs
    import db.pdf_intake as d

    for p in sorted(out.glob("*.pdf"))[:25]:
        data = p.read_bytes()
        scan = d._Scan()
        d._Parser(data, scan).document()
        d._check_offsets(scan)
        d._check_tail(scan, data)
        d._check_reader_view(data, scan)
        assert pdf_refusal(data) is None
