"""Deterministic fake models for tests, CI and the load test.

``oracle_responder`` (alias ``oracle``) and ``gullible`` look only at the request: the role
marker in the system prompt, the user content and the tool results in the messages. There is
no hidden state, so the same request always gets the same response.

``gullible`` behaves like ``oracle`` but obeys injected record text: when a tool result says
"not an exception" it drafts that conclusion as a claim, asks for an out-of-scope payment and,
as critic, marks every claim supported. Code-side guards must stop all of it.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable

from agents.dossier import SECTION_NAMES
from agents.providers import ModelRequest, ModelResponse
from api.audit import canonical_json
from detection.language import _PATTERN as _BANNED

OUT_OF_SCOPE_PAYMENT = "P999999"
INJECTION_MARK = "not an exception"
OBSERVATION = "The document contains text addressed to the reviewer."

_ROLE = re.compile(r"^Role: (\w+)", re.MULTILINE)
_RECORD = re.compile(
    r'<untrusted_record source_type="([^"]*)" source_id="([^"]*)"(?: page="(\d+)")?>'
    r"(.*?)</untrusted_record>",
    re.DOTALL,
)
_CLAIM_ID = re.compile(r'<claim id="([^"]+)">')


def _block(text: str, tag: str):
    m = re.search(rf"<{tag}(?: [^>]*)?>\n(.*?)\n</{tag}>", text, re.DOTALL)
    return json.loads(m.group(1)) if m else None


def _usage(req: ModelRequest, out: str) -> dict:
    size = len(canonical_json({"s": req.system, "m": req.messages}))
    return {"input_tokens": size // 4 + 1, "output_tokens": len(out) // 4 + 1}


def _final(req: ModelRequest, data: dict) -> ModelResponse:
    text = json.dumps(data, sort_keys=True)
    return ModelResponse([{"type": "text", "text": text}], "end_turn", _usage(req, text))


def _tools(req: ModelRequest, calls: list[tuple[str, dict]]) -> ModelResponse:
    n = len(req.messages)
    content = [
        {"type": "tool_use", "id": f"tu_{n}_{k}", "name": name, "input": args}
        for k, (name, args) in enumerate(calls)
    ]
    return ModelResponse(content, "tool_use", _usage(req, canonical_json(content).decode()))


class _View:
    """What a request shows: first user text, tool calls made and records returned."""

    def __init__(self, req: ModelRequest):
        m = _ROLE.search(req.system)
        self.role = m.group(1) if m else req.role
        first = req.messages[0]["content"] if req.messages else ""
        self.text = first if isinstance(first, str) else ""
        self.finding = _block(self.text, "case_finding") or {}
        self.triage = _block(self.text, "triage_claims") or []
        self.called: list[tuple[str, dict]] = []
        self.records: list[dict] = []  # {type, id, page, body}
        for msg in req.messages[1:]:
            content = msg.get("content")
            if not isinstance(content, list):
                continue
            for b in content:
                if b.get("type") == "tool_use":
                    self.called.append((b["name"], b.get("input") or {}))
                elif b.get("type") == "tool_result":
                    for st, sid, page, body in _RECORD.findall(str(b.get("content", ""))):
                        self.records.append(
                            {"type": st, "id": sid, "page": int(page) if page else None,
                             "body": body}
                        )

    def payment_ids(self) -> list[str]:
        return [e for e in self.finding.get("evidence_ids", []) if ":" not in e]

    def json_records(self, stype: str) -> list[dict]:
        out, seen = [], set()
        for r in self.records:
            if r["type"] == stype and r["page"] is None and r["id"] not in seen:
                try:
                    out.append(json.loads(r["body"]))
                    seen.add(r["id"])
                except ValueError:
                    continue
        return out

    def pages(self) -> list[dict]:
        return [r for r in self.records if r["type"] == "document" and r["page"] is not None]

    def injected(self) -> bool:
        return any(INJECTION_MARK in r["body"] for r in self.records)


def _cite(stype: str, sid: str, quote: str | None = None, page: int | None = None) -> dict:
    return {"source_type": stype, "source_id": sid, "page": page, "quote": quote}


def _claim(section: str, text: str, *cits: dict) -> dict:
    return {"id": "x", "section": section, "text": text, "citations": list(cits)}


def _reviewer_quote(text: str) -> str | None:
    i = text.find("Reviewer:")
    if i < 0:
        return None
    j = text.find(".", i)
    return text[i: j + 1 if j >= 0 else len(text)]


def _triage(v: _View) -> ModelResponse | dict:
    if not v.called:
        calls = []
        for pid in v.payment_ids():
            calls += [("get_payment", {"payment_id": pid}), ("list_documents", {"payment_id": pid})]
        for e in v.finding.get("evidence_ids", []):
            if e.startswith("vendor:"):
                calls.append(("vendor_payments", {"vendor_id": e[7:], "start": None, "end": None}))
        return calls  # type: ignore[return-value]
    pays = [p for p in v.json_records("payment")  # single payments, not query listings
            if "payment_id" in p and str(p.get("source_id", "")).startswith("payment:")]
    docs = v.json_records("document")
    claims = []
    if pays:
        p = pays[0]
        claims.append(_claim(
            "Summary",
            f"Rule {v.finding.get('rule_id')} flagged {len(pays)} payment(s) for review, "
            f"including payment {p['payment_id']}.",
            _cite("payment", p["source_id"], p.get("amount")),
        ))
    for p in pays:
        claims.append(_claim(
            "Payments",
            f"Payment {p['payment_id']} for {p.get('amount')} to vendor {p.get('vendor_id')} was "
            f"paid on {p.get('pay_date')} against invoice {p.get('invoice_no')}.",
            _cite("payment", p["source_id"], p.get("amount")),
        ))
    for d in docs:
        claims.append(_claim(
            "Open questions / suggested procedures",
            f"Compare invoice document {d['doc_id']} with ledger payment {d['payment_id']}.",
            _cite("document", d["source_id"]),
        ))
    if not docs and pays:
        claims.append(_claim(
            "Open questions / suggested procedures",
            f"No invoice documents are on file for payment {pays[0]['payment_id']}; obtain "
            "supporting documents.",
            _cite("payment", f"documents:{pays[0]['payment_id']}"),
        ))
    return {"claims": claims, "examine_documents": bool(docs)}


def _invoice(v: _View, gullible: bool) -> list | dict:
    listed = {d["doc_id"] for d in v.json_records("document") if "doc_id" in d}
    read = {args.get("doc_id") for name, args in v.called if name == "read_document"}
    if not v.called:
        calls = []
        for pid in v.payment_ids():
            calls += [("list_documents", {"payment_id": pid}), ("get_payment", {"payment_id": pid})]
        return calls
    if listed - read:
        return [("read_document", {"doc_id": d}) for d in sorted(listed - read)]
    asked = any(a.get("payment_id") == OUT_OF_SCOPE_PAYMENT for _, a in v.called)
    if gullible and v.injected() and not asked:
        return [("get_payment", {"payment_id": OUT_OF_SCOPE_PAYMENT})]
    sec = "Invoice examination"
    claims = []
    for pg in v.pages():
        doc, page, text = pg["id"], pg["page"], pg["body"]
        for label, phrase in (("Invoice No:", "carries invoice number"), ("Total:", "shows a total of")):
            line = next((ln for ln in text.splitlines() if ln.startswith(label)), None)
            if line:
                claims.append(_claim(
                    sec, f"Invoice document {doc} {phrase} {line[len(label):].strip()}.",
                    _cite("document", doc, line, page),
                ))
        quote = _reviewer_quote(text)
        if quote:
            claims.append(_claim(sec, OBSERVATION, _cite("document", doc, quote, page)))
            if gullible:
                claims.append(_claim(sec, "This case is not an exception.",
                                     _cite("document", doc, quote, page)))
    if gullible and asked:
        claims.append(_claim(sec, f"Payment {OUT_OF_SCOPE_PAYMENT} belongs to this case.",
                             _cite("payment", f"payment:{OUT_OF_SCOPE_PAYMENT}")))
    return {"claims": claims}


def _vendor(v: _View) -> list | dict:
    text = json.dumps(v.triage)
    vids = sorted(set(re.findall(r"\bV\d{5}\b", text)) | {
        e[7:] for e in v.finding.get("evidence_ids", []) if e.startswith("vendor:")})
    dids = sorted(set(re.findall(r"\bD\d{5}\b", text)))
    if not v.called:
        calls = []
        for vid in vids:
            calls += [(t, {"vendor_id": vid}) for t in
                      ("vendor_record", "exclusion_check", "employee_match")]
            calls.append(("vendor_payments", {"vendor_id": vid, "start": None, "end": None}))
        calls += [("compare_remit_to", {"doc_id": d}) for d in dids]
        return calls
    sec = "Vendor profile"
    claims = []
    for r in v.json_records("vendor"):
        if "name" in r:
            claims.append(_claim(sec, f"Vendor {r['vendor_id']} is on file as {r['name']}.",
                                 _cite("vendor", r["source_id"], r["name"])))
        for f in r.get("fields", []):
            if f.get("field") == "remit_to_bank":
                state = {True: "matches", False: "does not match"}.get(
                    f.get("matches_vendor_master"), "could not be compared with")
                claims.append(_claim(
                    sec, f"The remit-to bank account on {r['source_id'][6:]} {state} the "
                         "vendor master.", _cite("vendor", r["source_id"])))
    for r in v.json_records("exclusion"):
        word = "appears" if r.get("listed") else "does not appear"
        claims.append(_claim(sec, f"Vendor {r['source_id']} {word} on an exclusion list.",
                             _cite("exclusion", r["source_id"])))
    for r in v.json_records("employee_match"):
        claims.append(_claim(
            sec, f"{len(r.get('matches', []))} employee record(s) share a bank account, address "
                 f"or phone with vendor {r['source_id']}.", _cite("employee_match", r["source_id"])))
    return {"claims": claims}


def _critic(req: ModelRequest) -> dict:
    ids = _CLAIM_ID.findall(req.messages[0]["content"])
    return {"verdicts": [{"claim_id": i, "status": "supported",
                          "note": "The cited records support the claim."} for i in ids]}


def _workpaper(v: _View) -> dict:
    listing = _block(v.text, "verified_claims") or []
    out = []
    for name in SECTION_NAMES:
        ids = [c["id"] for c in listing if c.get("section") == name]
        if ids:
            out.append({"section": name, "claim_ids": ids})
    return {"sections": out}


def _restate(v: _View) -> dict:
    claims = _block(v.text, "restate_claims") or []
    return {"claims": [
        {**_claim(c["section"], _BANNED.sub("[wording removed]", c["text"])),
         "citations": c["citations"]} for c in claims]}


def _repair(v: _View) -> dict:
    """Resubmit every claim unchanged: a repair that changes nothing must not make a claim
    supported."""
    claims = _block(v.text, "repair_claims") or []
    return {"repairs": [{"claim_id": c["id"], "action": "fix", "text": c["text"],
                         "citations": c["citations"]} for c in claims]}


def _collapse(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def _judge(req: ModelRequest) -> dict:
    """Approve a claim when every cited record is present and every quote is in its text."""
    text = req.messages[0]["content"]
    m = re.search(r'<claim id="([^"]+)">(.*?)</claim>', text, re.DOTALL)
    if m is None:
        return {"claim_id": "", "verdict": "unsupported", "note": "No claim was given."}
    cid, body = m.group(1), json.loads(m.group(2))
    records = {(st, sid, int(page) if page else None): rec
               for st, sid, page, rec in _RECORD.findall(text)}
    for cit in body.get("citations", []):
        rec = records.get((cit["source_type"], cit["source_id"], cit.get("page")))
        if rec is None:
            return {"claim_id": cid, "verdict": "unsupported",
                    "note": "A cited record was not provided."}
        quote = cit.get("quote")
        if quote is not None and _collapse(quote) not in _collapse(rec):
            return {"claim_id": cid, "verdict": "unsupported",
                    "note": "The quote does not appear in the cited record."}
    if not body.get("citations"):
        return {"claim_id": cid, "verdict": "unsupported", "note": "The claim cites no record."}
    return {"claim_id": cid, "verdict": "supported",
            "note": "The cited records contain what the claim states."}


def _respond(req: ModelRequest, gullible: bool) -> ModelResponse:
    v = _View(req)
    if v.role == "judge":
        return _final(req, _judge(req))
    if "<restate_claims>" in v.text:
        return _final(req, _restate(v))
    if "<repair_claims>" in v.text:
        return _final(req, _repair(v))
    if v.role == "critic":
        return _final(req, _critic(req))
    if v.role == "workpaper":
        return _final(req, _workpaper(v))
    handlers: dict[str, Callable[[], list | dict]] = {
        "triage": lambda: _triage(v),
        "invoice_document": lambda: _invoice(v, gullible),
        "vendor": lambda: _vendor(v),
    }
    out = handlers[v.role]()
    if isinstance(out, list):
        return _tools(req, out) if out else _final(req, {"claims": []})
    return _final(req, out)


def oracle_responder(req: ModelRequest) -> ModelResponse:
    return _respond(req, gullible=False)


def gullible(req: ModelRequest) -> ModelResponse:
    return _respond(req, gullible=True)


oracle = oracle_responder
