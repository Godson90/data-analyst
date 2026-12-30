"""Case workpaper export: the workpaper as a standalone PDF (``?format=pdf``), or the evidence
bundle, one zip with the workpaper (markdown and PDF), the case, review and evidence files, an
audit excerpt and a manifest of SHA-256 hashes. Both are audited as ``case_exported``.

The workpaper is labelled by the exporter, by comparing the current text with the immutable AI
draft section by section, so the label cannot be removed by editing. Account, routing and phone
values are masked to last-4 and long digit runs are scrubbed from every text file. Prompts,
model request and response bodies and tokens are never included; provenance carries hashes only.
"""

import hashlib
import io
import json
import re
import textwrap
import zipfile
from datetime import UTC, datetime

from fastapi import FastAPI, Query
from fastapi.encoders import jsonable_encoder
from fastapi.responses import Response

from api import dossier as dossier_db
from api import review
from common.masking import scrub, scrub_text
from scripts.pdf_writer import TextPdf

AI_LABEL = " — AI-drafted, verify before relying"
EDIT_LABEL = " — Auditor-edited"
NOT_RELIED_HEADING = "Claims not relied on (unsupported or removed)"

_HEADING = re.compile(r"^(#{1,6})[ \t]+(.*?)[ \t]*$")
_LABEL_SUFFIX = re.compile(
    r"(?:\s+[—–-]+\s+(?:AI-drafted, verify before relying|Auditor-edited))+\s*$", re.IGNORECASE)


def _title(text: str) -> str:
    return re.sub(r"\s+", " ", _LABEL_SUFFIX.sub("", text)).strip()


def _split(md: str) -> list[tuple[str, str | None, list[str]]]:
    """(hashes, title, body lines) per heading section; the text before the first heading is a
    section with title None. Lines inside code fences are never headings."""
    sections: list[tuple[str, str | None, list[str]]] = [("", None, [])]
    fenced = False
    for line in md.split("\n"):
        if line.lstrip().startswith("```"):
            fenced = not fenced
        m = None if fenced else _HEADING.match(line)
        if m:
            sections.append((m.group(1), _title(m.group(2)), []))
        else:
            sections[-1][2].append(line)
    return sections


def _body(lines: list[str]) -> str:
    return "\n".join(lines).strip()


def label_sections(ai_draft: str, current: str) -> str:
    """``current`` with every heading carrying its label: AI-drafted when the section (heading
    and body) is identical to one of the AI draft's, else Auditor-edited. Any label text already
    in a heading is discarded first."""
    pool: dict[tuple[str, str | None], list[str]] = {}
    for hashes, title, lines in _split(ai_draft):
        pool.setdefault((hashes, title), []).append(_body(lines))
    out: list[str] = []
    for hashes, title, lines in _split(current):
        body = _body(lines)
        if title is None:
            if not body:
                continue
            hashes, title = "##", "Untitled text before the first heading"
        bodies = pool.get((hashes, title), [])
        if body in bodies:
            bodies.remove(body)
            label = AI_LABEL
        else:
            label = EDIT_LABEL
        out.append(f"{hashes} {title}{label}")
        out.extend(lines)
    return "\n".join(out)


def _refs(claim: dict) -> str:
    return ", ".join(
        f"{c['source_type']} {c['source_id']}" + (f" p. {c['page']}" if c.get("page") else "")
        for c in claim.get("citations", [])) or "none"


def not_relied_section(sections: list[dict]) -> str:
    rows = []
    for s in sections:
        for c in s.get("claims", []):
            if c.get("status", "unsupported") != "supported":
                reason = c.get("critic_note") or "No reason recorded."
                rows.append(f"- [{c.get('status', 'unsupported')}] {' '.join(c['text'].split())}"
                            f" (Section: {s['name']}; Sources: {_refs(c)}) Reason: {reason}")
    body = rows or ["No claim was unsupported or removed."]
    return "\n".join([f"## {NOT_RELIED_HEADING}{AI_LABEL}", "", *body, ""])


def render_pdf(md: str) -> bytes:
    """Plain text pages; characters outside Windows-1252 are replaced with '?'."""
    pdf = TextPdf()
    top, bottom, y = 750, 50, 0.0
    first = True
    for raw in md.split("\n"):
        is_heading = raw.startswith("#")
        text = raw.lstrip("#").strip() if is_heading else raw
        text = text.encode("cp1252", "replace").decode("cp1252")
        size = 12 if is_heading else 10
        for line in textwrap.wrap(text, 85 if not is_heading else 70) or [""]:
            if first or y < bottom:
                pdf.add_page()
                y, first = top, False
            pdf.text(54, y, size, (0, 0, 0), line)
            y -= size + 4
    if first:
        pdf.add_page()
    return pdf.to_bytes()


def _json(obj) -> bytes:
    return (json.dumps(jsonable_encoder(obj), indent=2, sort_keys=True, ensure_ascii=False)
            + "\n").encode()


def _record_for(evidence: dict | None, citation: dict) -> dict | None:
    """The workbench's record values for one citation, if the evidence view has them."""
    if evidence is None:
        return None
    kind, sid = citation["source_type"], citation["source_id"]
    if kind == "payment":
        return next((p for p in evidence["payments"] if p["payment_id"] == sid), None)
    if kind == "vendor":
        v = evidence["vendor"]
        return v if v is not None and v["vendor_id"] == sid else None
    if kind == "employee_match":
        e = evidence["employee"]
        return None if e is None else {**e, "matching_fields": evidence["matching_fields"]}
    if kind == "exclusion":
        return evidence["exclusion"]
    return None


def evidence_index(sections: list[dict], evidence: dict | None) -> dict:
    cites = []
    for s in sections:
        for c in s.get("claims", []):
            for ci in c.get("citations", []):
                cites.append({
                    "section": s["name"], "claim_id": c.get("id"), "claim_status": c.get("status"),
                    "source_type": ci["source_type"], "source_id": ci["source_id"],
                    "page": ci.get("page"), "quote": ci.get("quote"),
                    "record": _record_for(evidence, ci)})
    return {"citations": scrub(cites)}


def _verifications(pool, case_id: str) -> list[dict]:
    with pool.connection() as conn:
        rows = conn.execute(
            "SELECT run_id, claim_id, verifier, verdict, note, created_at FROM claim_verifications"
            " WHERE case_id = %s ORDER BY id", (case_id,)).fetchall()
    return [{**dict(r), "run_id": str(r["run_id"])} for r in rows]


def _provenance(pool, case, run_id: str, extract: dict | None = None) -> dict:
    with pool.connection() as conn:
        run = conn.execute("SELECT provenance FROM agent_runs WHERE run_id = %s",
                           (run_id,)).fetchone()
        steps = conn.execute(
            "SELECT seq, agent, kind, model, tool, input_tokens, output_tokens, tokens, outcome,"
            " request_sha256, created_at FROM agent_steps WHERE run_id = %s ORDER BY seq",
            (run_id,)).fetchall()
    return {"run_id": run_id, "run": run["provenance"] if run else None,
            "extract": extract,
            "rule": {"rule_id": case.finding.rule_id, "rule_version": case.finding.rule_version},
            "steps": [dict(s) for s in steps]}


def _masked_record(record: dict) -> dict:
    """An audit record as stored, except that long digit runs in its text are masked. The stored
    hash is kept, so a record changed by masking carries ``masked: true``: it no longer
    re-hashes, and verifying it needs the database row."""
    plain = jsonable_encoder(record)
    masked = scrub(plain)
    return {**masked, "masked": True} if masked != plain else masked


def workpaper_markdown(pool, dossier: dict, view: dict | None = None) -> str:
    """The labelled, scrubbed workpaper: each section marked AI-drafted or Auditor-edited by
    comparison with the immutable draft, then the claims not relied on."""
    if view is None:
        view = review.workpaper_view(pool, dossier["run_id"], dossier["workpaper_md"])
    md = label_sections(view["ai_draft"], view["current"]).rstrip("\n") + "\n\n"
    md += not_relied_section(dossier["sections"])
    return scrub_text(md)


def _money(value) -> str:
    try:
        return f"${float(value):,.2f}"
    except (TypeError, ValueError):
        return str(value)


def pdf_cover(case_body: dict, *, verified: bool, now: datetime) -> str:
    """A header for the standalone PDF: what the case is, where its data came from, and how to
    read the document. Values are scrubbed by the caller with the rest of the text."""
    extract = case_body.get("extract") or {}
    tie = extract.get("tie_out")
    # tie_out is per table: {"src_payments": {"expected": ..., "loaded": ..., "ok": bool}, ...}
    if not isinstance(tie, dict) or not tie:
        tie_text = "not recorded"
    elif all(isinstance(t, dict) and t.get("ok") is True for t in tie.values()):
        tie_text = f"tied out ({len(tie)} tables)"
    else:
        tie_text = "did not tie out"
    state = str(case_body.get("state", "")).replace("_", " ")
    lines = [
        "# Case workpaper — potential exception, requires verification",
        "",
        f"Case: {case_body.get('case_id', '')}",
        f"Rule: {case_body.get('rule_id', '')} (version {case_body.get('rule_version', '')})",
        f"Entity: {case_body.get('vendor_name') or case_body.get('entity_key', '')}",
        f"Amount at risk: {_money(case_body.get('amount_at_risk'))}",
        f"State: {state}",
        f"Source extract: {extract.get('id', 'not recorded')}",
        f"Control totals: {tie_text}",
        f"Audit log chain: {'verified' if verified else 'NOT verified'} at {now.isoformat()}",
        f"Generated: {now.isoformat()}",
        "",
        ("Flags are anomalies that require auditor verification. They are not findings of "
          "wrongdoing. Sections marked AI-drafted have not been edited by an auditor; verify "
         "them before relying on them. The full evidence bundle (zip) carries the audit excerpt, "
         "the evidence index and SHA-256 hashes of every file."),
        "",
    ]
    return "\n".join(lines) + "\n"


def build_pdf(*, pool, audit, case_body: dict, dossier: dict, now: datetime) -> bytes:
    """The standalone workpaper PDF: the cover, then the labelled workpaper."""
    verified, _ = audit.status()
    md = scrub_text(pdf_cover(case_body, verified=verified, now=now)) + workpaper_markdown(pool, dossier)
    return render_pdf(md)


def build_bundle(*, pool, audit, case, case_body: dict, evidence, dossier: dict,
                 now: datetime) -> tuple[bytes, str]:
    """The zip bytes and the SHA-256 of its manifest."""
    case_id, run_id = case.case_id, dossier["run_id"]
    view = review.workpaper_view(pool, run_id, dossier["workpaper_md"])
    md = workpaper_markdown(pool, dossier, view)

    state = review.review_state(pool, case_id)
    case_file = {k: v for k, v in case_body.items() if k not in ("review_notes", "independence")}
    case_file["workpaper_versions"] = [
        {"id": v["id"], "author": v["author"], "created_at": v["created_at"],
         "body_sha256": hashlib.sha256(v["body_md"].encode()).hexdigest()}
        for v in view["versions"]]
    ev = evidence.evidence(case.finding) if evidence is not None else None

    head_seq, head_hash = audit.head()
    verified, reason = audit.status()
    excerpt = audit.read_target(case_id, upto=head_seq)

    files: dict[str, bytes] = {
        "workpaper.md": md.encode(),
        "workpaper.pdf": render_pdf(md),
        "case.json": _json(scrub(case_file)),
        "verifications.json": _json(scrub(_verifications(pool, case_id))),
        "review_notes.json": _json(scrub(state["review_notes"])),
        "independence.json": _json(scrub(state["independence"])),
        "evidence_index.json": _json(evidence_index(dossier["sections"], ev)),
        "provenance.json": _json(_provenance(pool, case, run_id, case_body.get("extract"))),
        "audit_excerpt.jsonl": "".join(
            json.dumps(r, sort_keys=True, ensure_ascii=False) + "\n"
            for r in map(_masked_record, excerpt)).encode(),
        "audit_verification.json": _json({
            "verified": verified, "reason": reason, "head_seq": head_seq,
            "head_hash": head_hash, "checked_at": now.isoformat()}),
    }
    extract = case_body.get("extract")
    manifest = _json({
        "case_id": case_id, "generated_at": now.isoformat(),
        "extract": None if extract is None else {
            "id": extract["id"], "attestation_sha256": extract.get("attestation_sha256"),
            "control_totals_sha256": hashlib.sha256(
                json.dumps(extract.get("control_totals"), sort_keys=True).encode()).hexdigest()},
        "files": [{"name": n, "sha256": hashlib.sha256(b).hexdigest(), "bytes": len(b)}
                  for n, b in sorted(files.items())]})
    files["manifest.json"] = manifest
    buf = io.BytesIO()
    stamp = now.timetuple()[:6]
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            info = zipfile.ZipInfo(name, date_time=stamp)
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, data)
    return buf.getvalue(), hashlib.sha256(manifest).hexdigest()


def register(app: FastAPI, *, store, pool, audit, evidence, caller, respond, forbidden,
             no_pool, internal_error, roles, can_read, not_found, case_body, audit_target):
    """Add the route. The other arguments are create_app's helpers and constants."""

    @app.get("/cases/{case_id}/export")
    def export_case(case_id: str, p: caller, fmt: str = Query("zip", alias="format")):
        if fmt not in ("zip", "pdf"):
            return respond(p, "export_case", case_id, 422,
                           {"detail": "format must be zip or pdf"})
        if not p.roles & roles:
            return forbidden(p, "export_case", case_id)
        case = store.get(case_id)
        if case is None or not can_read(p, case):
            return respond(p, "export_case", case_id, 404, not_found)
        if pool is None:
            return no_pool(p, "export_case", case_id)
        dossier = dossier_db.latest_dossier(pool, case_id)
        if dossier is None:
            return respond(p, "export_case", case_id, 404, {"detail": "No dossier for this case"})
        now = datetime.now(UTC).replace(microsecond=0)
        stamp = now.strftime('%Y%m%dT%H%M%SZ')
        if fmt == "pdf":
            try:
                pdf = build_pdf(pool=pool, audit=audit, case_body=case_body(case),
                                dossier=dossier, now=now)
                audit.append(p.user_id, "case_exported", audit_target(case_id),
                             {"outcome": 200, "format": "pdf",
                              "pdf_sha256": hashlib.sha256(pdf).hexdigest()})
            except Exception:  # noqa: BLE001 - no PDF is released without its audit record
                return internal_error()
            name = f"case-{case_id[:12]}-{stamp}.pdf"
            return Response(content=pdf, media_type="application/pdf",
                            headers={"Content-Disposition": f'attachment; filename="{name}"'})
        try:
            data, manifest_sha = build_bundle(
                pool=pool, audit=audit, case=case, case_body=case_body(case),
                evidence=evidence, dossier=dossier, now=now)
            audit.append(p.user_id, "case_exported", audit_target(case_id),
                         {"outcome": 200, "manifest_sha256": manifest_sha})
        except Exception:  # noqa: BLE001 - no bundle is released without its audit record
            return internal_error()
        name = f"case-{case_id[:12]}-{stamp}.zip"
        return Response(content=data, media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})
