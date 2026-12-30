import hashlib
import io
import json
import re
import uuid
import zipfile
from decimal import Decimal

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from api.evidence import EvidenceIndex
from api.export import AI_LABEL, EDIT_LABEL, label_sections
from api.main import create_app

pytestmark = pytest.mark.usefixtures("independent")  # see conftest

BANK = "123456789012"
BANK2 = "987654321098"
FILES = {
    "workpaper.md", "workpaper.pdf", "case.json", "verifications.json", "review_notes.json",
    "independence.json", "evidence_index.json", "provenance.json", "audit_excerpt.jsonl",
    "audit_verification.json", "manifest.json",
}
DRAFT = ("# Workpaper draft\n\nBanner line.\n\n## Summary\n\n- Two payments match.\n\n"
         "## Payments\n\n- pay-1a and pay-1b.\n")


def _pay(pid):
    return {"payment_id": pid, "vendor_id": "V1", "invoice_no": "INV-1",
            "invoice_date": pd.Timestamp("2026-02-01"), "pay_date": pd.Timestamp("2026-03-04"),
            "amount": Decimal("1300.00"), "agency": "DOT", "po_id": None, "cardholder_id": None}


@pytest.fixture
def eclient(store, audit, verifier, clean_db, monkeypatch) -> TestClient:
    monkeypatch.delenv("WEB_ORIGIN", raising=False)
    inputs = {
        "payments": pd.DataFrame([_pay(f"pay-{n}{s}") for n in (1, 2, 3) for s in "ab"]),
        "vendors": pd.DataFrame([{"vendor_id": "V1", "name": "Acme", "tin": "11-1111111",
                                  "address": "1 Main St", "bank_account": BANK,
                                  "phone": "555 010 0100"}]),
        "employees": pd.DataFrame([{"employee_id": "E1", "name": "Jane Roe", "address": "x",
                                    "bank_account": None, "phone": None}]),
        "exclusions": pd.DataFrame([{"source": "SAM", "name": "Other", "tin": "99-9999999"}]),
    }
    return TestClient(create_app(store, audit, verifier, pool=clean_db,
                                 evidence=EvidenceIndex(inputs)))


@pytest.fixture
def run_id(clean_db, case_ids):
    rid = str(uuid.uuid4())
    claim = lambda i, status, note=None, quote=None: {
        "id": i, "text": f"claim {i} acct {BANK}", "status": status, "critic_note": note,
        "checked": status == "supported",
        "citations": [{"source_type": "payment", "source_id": "pay-1a", "page": None,
                       "quote": quote}]}
    body = {"sections": [{"name": "Summary", "claims": [
        claim("c1", "supported", quote=f"paid to {BANK}"),
        claim("c2", "unsupported", "No cited record shows this."),
        claim("c3", "removed", "States a disposition.")]}]}
    prov = {"graph_version": "g1", "prompts": {"triage": "ab" * 32}, "models": {"triage": "m"}}
    with clean_db.connection() as conn:
        conn.execute("INSERT INTO agent_runs (run_id, case_id, requested_by, provenance)"
                     " VALUES (%s,%s,'auditor-1',%s)", (rid, case_ids["a1"], Jsonb(prov)))
        conn.execute("INSERT INTO dossiers (run_id, case_id, body, workpaper_md) VALUES"
                     " (%s,%s,%s,%s)", (rid, case_ids["a1"], Jsonb(body), DRAFT))
        conn.execute(
            "INSERT INTO agent_steps (run_id, seq, agent, kind, model, request, response,"
            " request_sha256, outcome) VALUES (%s,1,'triage','model','m',%s,%s,'deadbeef','ok')",
            (rid, Jsonb({"prompt": "SECRET PROMPT TEXT"}), Jsonb({"text": "SECRET RESPONSE"})))
    return rid


def test_bundle_carries_extract_control_totals_tie_out_and_attestation(
        eclient, auth, case_ids, run_id, clean_db):
    with clean_db.connection() as conn:
        eid = conn.execute("SELECT extract_id FROM cases WHERE case_id = %s",
                           (case_ids["a1"],)).fetchone()["extract_id"]
        conn.execute(
            "UPDATE data_extracts SET control_totals = %s, tie_out = %s, attestation_sha256 = %s"
            " WHERE extract_id = %s",
            (Jsonb({"payments": {"rows": 6, "amount": "7800.00"}}),
             Jsonb({"payments": {"ok": True}}), "ab" * 32, eid))
    z = _zip(_export(eclient, case_ids["a1"], auth("auditor-1", "auditor")))
    case = json.loads(z.read("case.json"))
    assert case["extract"]["control_totals"] == {"payments": {"rows": 6, "amount": "7800.00"}}
    assert case["extract"]["tie_out"] == {"payments": {"ok": True}}
    assert case["extract"]["attestation_sha256"] == "ab" * 32
    prov = json.loads(z.read("provenance.json"))
    assert prov["extract"]["attestation_sha256"] == "ab" * 32
    assert prov["extract"]["tie_out"] == {"payments": {"ok": True}}
    manifest = json.loads(z.read("manifest.json"))
    assert manifest["extract"]["id"] == str(eid)
    assert manifest["extract"]["attestation_sha256"] == "ab" * 32
    assert len(manifest["extract"]["control_totals_sha256"]) == 64
    for f in manifest["files"]:  # hashing of every file is unchanged
        assert hashlib.sha256(z.read(f["name"])).hexdigest() == f["sha256"]


def _export(client, case, headers):
    return client.get(f"/cases/{case}/export", headers=headers)


def _zip(r) -> zipfile.ZipFile:
    assert r.status_code == 200, r.text
    return zipfile.ZipFile(io.BytesIO(r.content))


def _edit(client, case, headers, body):
    r = client.post(f"/cases/{case}/dossier/workpaper", headers=headers, json={"body_md": body})
    assert r.status_code == 200, r.text


def test_bundle_lists_exactly_these_files_and_manifest_hashes_match(eclient, auth, case_ids,
                                                                     run_id):
    r = _export(eclient, case_ids["a1"], auth("auditor-1", "auditor"))
    assert r.headers["content-type"] == "application/zip"
    assert re.fullmatch(
        rf'attachment; filename="case-{case_ids["a1"][:12]}-\d{{8}}T\d{{6}}Z\.zip"',
        r.headers["content-disposition"])
    z = _zip(r)
    assert set(z.namelist()) == FILES
    manifest = json.loads(z.read("manifest.json"))
    assert {f["name"] for f in manifest["files"]} == FILES - {"manifest.json"}
    for f in manifest["files"]:
        assert hashlib.sha256(z.read(f["name"])).hexdigest() == f["sha256"]
    assert z.read("workpaper.pdf").startswith(b"%PDF-1.4")


def test_unedited_draft_every_section_ai_drafted(eclient, auth, case_ids, run_id):
    z = _zip(_export(eclient, case_ids["a1"], auth("sup-1", "supervisor")))
    md = z.read("workpaper.md").decode()
    assert f"## Summary{AI_LABEL}" in md and f"## Payments{AI_LABEL}" in md
    assert EDIT_LABEL not in md


def test_label_survives_edit_that_deletes_label_text(eclient, auth, case_ids, run_id):
    h = auth("auditor-1", "auditor")
    edited = ("# Workpaper draft\n\nBanner line.\n\n## Summary\n\n- Two payments match.\n\n"
              "## Payments\n\n- pay-1a and pay-1b, and I checked the dates.\n\n"
              "## My procedures\n\n- Called the vendor.\n")
    _edit(eclient, case_ids["a1"], h, edited)
    md = _zip(_export(eclient, case_ids["a1"], h)).read("workpaper.md").decode()
    assert f"## Summary{AI_LABEL}\n" in md  # unchanged: AI-drafted though the edit has no label
    assert f"## Payments{EDIT_LABEL}\n" in md
    assert f"## My procedures{EDIT_LABEL}\n" in md


def test_typed_label_is_not_doubled_or_trusted(eclient, auth, case_ids, run_id):
    h = auth("auditor-1", "auditor")
    # The auditor types the AI label on a section they rewrote, and the edit label on one they
    # did not touch: both are decided by comparison with the draft.
    _edit(eclient, case_ids["a1"], h,
          "## Summary — AI-drafted, verify before relying\n\n- Rewritten.\n\n"
          "## Payments — Auditor-edited\n\n- pay-1a and pay-1b.\n")
    md = _zip(_export(eclient, case_ids["a1"], h)).read("workpaper.md").decode()
    assert f"## Summary{EDIT_LABEL}\n" in md
    assert f"## Payments{AI_LABEL}\n" in md
    assert md.count(AI_LABEL.strip()) == md.count("AI-drafted, verify")  # no stacking
    assert "Auditor-edited — " not in md


def test_label_sections_unit():
    ai = "## A\n\nx\n\n## B\n\ny\n"
    assert label_sections(ai, ai) == f"## A{AI_LABEL}\n\nx\n\n## B{AI_LABEL}\n\ny\n"
    out = label_sections(ai, "## B\n\ny\n\n## A\n\nz\n")
    assert f"## B{AI_LABEL}" in out and f"## A{EDIT_LABEL}" in out


def test_unsupported_and_removed_claims_shown_with_label_and_reason(eclient, auth, case_ids,
                                                                    run_id):
    md = _zip(_export(eclient, case_ids["a1"], auth("q-1", "qa"))).read("workpaper.md").decode()
    assert "claim c2" in md and "unsupported" in md and "No cited record shows this." in md
    assert "claim c3" in md and "removed" in md and "States a disposition." in md
    assert "claim c1" not in md.split("Claims not relied on")[1]


def test_no_unmasked_bank_number_anywhere(eclient, auth, case_ids, run_id, clean_db):
    h = auth("auditor-1", "auditor")
    _edit(eclient, case_ids["a1"], h, f"## Summary\n\n- Vendor account {BANK2} noted.\n")
    assert eclient.post(f"/cases/{case_ids['a1']}/notes", headers=h,
                        json={"text": f"call re {BANK}"}).status_code == 200
    z = _zip(_export(eclient, case_ids["a1"], h))
    for name in z.namelist():
        data = z.read(name)
        text = data.decode("latin-1")
        assert BANK not in text and BANK2 not in text, name
        for run in re.findall(rb"\d{9,}", data):
            assert run.decode() not in (BANK, BANK2), name
    assert "\u20261098" in z.read("workpaper.md").decode()  # last-4 kept


def test_no_nine_digit_run_in_any_export_file(eclient, auth, case_ids, run_id):
    """S9: besides the two planted numbers, no export file carries a 9+ digit run. For the PDF
    only the content streams are scanned: its xref table has long digit runs of its own, and
    ``pdf_writer`` does not compress, so the page text is plain bytes."""
    from common.masking import _LONG_DIGITS

    h = auth("auditor-1", "auditor")
    _edit(eclient, case_ids["a1"], h, f"## Summary\n\n- Vendor account {BANK2} noted.\n")
    z = _zip(_export(eclient, case_ids["a1"], h))
    for name in z.namelist():
        data = z.read(name)
        if name.endswith(".pdf"):
            assert b"/Filter" not in data, "scan assumes uncompressed content streams"
            streams = re.findall(rb"stream\n(.*?)\nendstream", data, re.DOTALL)
            assert streams, "no content streams found in workpaper.pdf"
            text = " ".join(s.decode("latin-1") for s in streams)
            assert "Tj" in text
        else:
            text = data.decode("utf-8", "replace")
        assert not _LONG_DIGITS.findall(text), name


def test_evidence_index_citations(eclient, auth, case_ids, run_id):
    z = _zip(_export(eclient, case_ids["a1"], auth("auditor-1", "auditor")))
    idx = json.loads(z.read("evidence_index.json"))
    c1 = next(c for c in idx["citations"] if c["claim_id"] == "c1")
    assert (c1["source_type"], c1["source_id"], c1["page"]) == ("payment", "pay-1a", None)
    assert c1["record"]["payment_id"] == "pay-1a" and c1["record"]["amount"] == "1300.00"
    assert BANK not in c1["quote"]


def test_no_tokens_prompts_or_bodies(eclient, auth, case_ids, run_id):
    z = _zip(_export(eclient, case_ids["a1"], auth("auditor-1", "auditor")))
    blob = b"".join(z.read(n) for n in z.namelist()).decode("latin-1")
    assert "SECRET PROMPT" not in blob and "SECRET RESPONSE" not in blob
    prov = json.loads(z.read("provenance.json"))
    assert prov["run"]["graph_version"] == "g1"
    assert prov["steps"][0]["request_sha256"] == "deadbeef"
    assert "request" not in prov["steps"][0] and "response" not in prov["steps"][0]


def test_case_json_and_review_files(eclient, auth, case_ids, run_id):
    h = auth("auditor-1", "auditor")
    eclient.post(f"/cases/{case_ids['a1']}/dossier/claims/c1/verification", headers=h,
                 json={"verdict": "disagree", "note": "cannot find it"})
    z = _zip(_export(eclient, case_ids["a1"], h))
    case = json.loads(z.read("case.json"))
    assert case["case_id"] == case_ids["a1"] and case["state"] == "open"
    assert case["rule_parameters"] == {} or isinstance(case["rule_parameters"], dict)
    assert "extract" in case and "history" in case
    ver = json.loads(z.read("verifications.json"))
    assert [(v["claim_id"], v["verdict"], v["note"]) for v in ver] == [
        ("c1", "disagree", "cannot find it")]
    assert json.loads(z.read("independence.json"))
    assert json.loads(z.read("review_notes.json")) == []


def test_audit_excerpt_all_actions_on_case_in_order(eclient, auth, audit, case_ids, run_id):
    h = auth("auditor-1", "auditor")
    c = case_ids["a1"]
    eclient.post(f"/cases/{c}/notes", headers=h, json={"text": "a note"})
    _edit(eclient, c, h, "## Summary\n\n- x\n")
    eclient.post(f"/cases/{c}/dossier/claims/c1/verification", headers=h,
                 json={"verdict": "agree", "note": ""})
    eclient.get(f"/cases/{c}", headers=h)
    eclient.post(f"/cases/{case_ids['a2']}/notes", headers=auth("auditor-2", "auditor"),
                 json={"text": "other case"})
    z = _zip(_export(eclient, c, h))
    rows = [json.loads(line) for line in z.read("audit_excerpt.jsonl").decode().splitlines()]
    actions = [r["action"] for r in rows]
    assert {"add_note", "workpaper_edited", "claim_verified", "read_case"} <= set(actions)
    assert all(r["target"] == c for r in rows)
    assert [r["seq"] for r in rows] == sorted(r["seq"] for r in rows)
    assert len(rows) == len([r for r in audit.read(limit=200) if r["target"] == c]) - 1
    ver = json.loads(z.read("audit_verification.json"))
    assert set(ver) >= {"verified", "reason", "head_seq", "head_hash"}
    assert ver["head_seq"] >= rows[-1]["seq"]


def test_role_matrix(eclient, auth, case_ids, run_id):
    a1 = case_ids["a1"]
    for user, role in (("auditor-1", "auditor"), ("s-1", "supervisor"), ("q-1", "qa")):
        assert _export(eclient, a1, auth(user, role)).status_code == 200, role
    assert _export(eclient, a1, auth("auditor-2", "auditor")).status_code == 404
    assert _export(eclient, a1, auth("o-1", "oversight")).status_code == 403
    assert _export(eclient, a1, auth("ad-1", "admin")).status_code == 403
    assert eclient.get(f"/cases/{a1}/export").status_code == 401
    assert _export(eclient, "f" * 64, auth("s-1", "supervisor")).status_code == 404


def test_no_dossier_404_and_no_independence_needed(eclient, auth, case_ids, run_id, clean_db):
    assert _export(eclient, case_ids["both"], auth("s-1", "supervisor")).status_code == 404
    with clean_db.connection() as conn:
        conn.execute("DELETE FROM independence_statements")
    assert _export(eclient, case_ids["a1"], auth("s-1", "supervisor")).status_code == 200


def test_export_audited_once_with_manifest_hash(eclient, auth, audit, case_ids, run_id):
    r = _export(eclient, case_ids["a1"], auth("s-1", "supervisor"))
    z = _zip(r)
    recs = [x for x in audit.read(limit=200) if x["action"] == "case_exported"]
    assert len(recs) == 1
    assert recs[0]["target"] == case_ids["a1"] and recs[0]["actor"] == "s-1"
    assert recs[0]["detail"] == {
        "outcome": 200, "manifest_sha256": hashlib.sha256(z.read("manifest.json")).hexdigest()}
    assert audit.verify()[0]


# --- Standalone PDF (``?format=pdf``) ---------------------------------------------------------

def _pdf(client, case, headers):
    return client.get(f"/cases/{case}/export", params={"format": "pdf"}, headers=headers)


def _pdf_text(data: bytes) -> str:
    assert b"/Filter" not in data, "scan assumes uncompressed content streams"
    streams = re.findall(rb"stream\n(.*?)\nendstream", data, re.DOTALL)
    assert streams
    runs = re.findall(rb"\((.*?)\) Tj", b"\n".join(streams), re.DOTALL)
    return "\n".join(r.replace(b"\\(", b"(").replace(b"\\)", b")").decode("cp1252") for r in runs)


def _set_tie_out(pool, case_id, tie_out):
    with pool.connection() as conn:
        eid = conn.execute("SELECT extract_id FROM cases WHERE case_id = %s",
                           (case_id,)).fetchone()["extract_id"]
        conn.execute("UPDATE data_extracts SET tie_out = %s WHERE extract_id = %s",
                     (Jsonb(tie_out), eid))


def test_pdf_export_is_a_standalone_pdf_with_cover_and_labels(eclient, auth, case_ids, run_id,
                                                               clean_db):
    _set_tie_out(clean_db, case_ids["a1"], {"src_payments": {"ok": True}, "src_vendors": {"ok": True}})
    r = _pdf(eclient, case_ids["a1"], auth("auditor-1", "auditor"))
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "application/pdf"
    assert re.fullmatch(
        rf'attachment; filename="case-{case_ids["a1"][:12]}-\d{{8}}T\d{{6}}Z\.pdf"',
        r.headers["content-disposition"])
    assert r.content.startswith(b"%PDF-1.4")
    text = _pdf_text(r.content)
    assert "potential exception, requires verification" in text
    assert f"Case: {case_ids['a1']}" in text
    assert "Control totals: tied out (2 tables)" in text
    assert "not findings of" in text  # the "anomalies, not findings of wrongdoing" banner
    assert "AI-drafted, verify before relying" in text
    assert "fraud" not in text.lower()


def test_pdf_cover_says_when_totals_did_not_tie_out(eclient, auth, case_ids, run_id, clean_db):
    _set_tie_out(clean_db, case_ids["a1"], {"src_payments": {"ok": True}, "src_vendors": {"ok": False}})
    text = _pdf_text(_pdf(eclient, case_ids["a1"], auth("auditor-1", "auditor")).content)
    assert "Control totals: did not tie out" in text


def test_pdf_export_scrubs_bank_numbers(eclient, auth, case_ids, run_id):
    from common.masking import _LONG_DIGITS

    h = auth("auditor-1", "auditor")
    _edit(eclient, case_ids["a1"], h, f"## Summary\n\n- Vendor account {BANK2} noted.\n")
    text = _pdf_text(_pdf(eclient, case_ids["a1"], h).content)
    assert BANK2 not in text
    assert not _LONG_DIGITS.findall(text)


def test_pdf_export_audited_with_its_hash(eclient, auth, audit, case_ids, run_id):
    r = _pdf(eclient, case_ids["a1"], auth("s-1", "supervisor"))
    recs = [x for x in audit.read(limit=200) if x["action"] == "case_exported"]
    assert len(recs) == 1
    assert recs[0]["detail"] == {
        "outcome": 200, "format": "pdf", "pdf_sha256": hashlib.sha256(r.content).hexdigest()}
    assert audit.verify()[0]


def test_pdf_export_same_role_rules_as_the_bundle(eclient, auth, case_ids, run_id):
    a1 = case_ids["a1"]
    assert _pdf(eclient, a1, auth("auditor-2", "auditor")).status_code == 404
    assert _pdf(eclient, a1, auth("o-1", "oversight")).status_code == 403
    assert eclient.get(f"/cases/{a1}/export", params={"format": "pdf"}).status_code == 401


def test_unknown_export_format_refused(eclient, auth, case_ids, run_id):
    r = eclient.get(f"/cases/{case_ids['a1']}/export", params={"format": "docx"},
                    headers=auth("auditor-1", "auditor"))
    assert r.status_code == 422
