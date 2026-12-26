"""Invoice documents in Postgres: raw remit-to fields plus redacted, model-bound page text.

Page text is stored only after ``redact_page``; the raw remit address, bank account and phone
go to the ``documents.remit_*`` columns and are compared in code, never shown to a model.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable
from pathlib import Path

import pandas as pd
from psycopg_pool import ConnectionPool
from pypdf import PdfReader

from detection.normalize import norm_digits, norm_text

DASH = "\u2014"
_LINE = re.compile(r"^(Remit to|Bank account|Phone):[ \t]*(.*?)[ \t]*$", re.MULTILINE)


class DocumentMismatch(Exception):
    """A document file does not match the sha256 recorded in its index."""


def _value(raw: str) -> str | None:
    raw = raw.strip()
    return None if raw in ("", DASH) else raw


def parse_remit(text: str) -> dict[str, str | None]:
    """Raw remit-to address, bank account and phone from the labelled lines (None if absent)."""
    out: dict[str, str | None] = {"address": None, "bank": None, "phone": None}
    keys = {"Remit to": "address", "Bank account": "bank", "Phone": "phone"}
    for label, val in _LINE.findall(text):
        out[keys[label]] = _value(val)
    return out


def _flag(invoice: str | None, master: str | None, norm) -> str:
    if invoice is None and master is None:
        return "yes"
    if invoice is None or master is None:
        return "no"
    return "yes" if norm(invoice) == norm(master) else "no"


def split_address(val: str | None) -> tuple[str | None, str | None]:
    """Split a raw remit address into (street, "City, ST"); city is None when absent."""
    if val is None:
        return None, None
    parts = val.rsplit(", ", 2)
    return (parts[0], ", ".join(parts[1:])) if len(parts) == 3 else (val, None)


def _last4(value: str) -> str:
    return "\u2026" + (norm_digits(value) or "")[-4:]


def redact_page(text: str, vendor: dict | None, sensitive_values: Iterable[str]) -> str:
    """Mask remit-to, bank and phone lines (keeping only a match flag) and every sensitive value."""
    vendor = vendor or {}

    def sub(m: re.Match) -> str:
        label, val = m.group(1), _value(m.group(2))
        if label == "Remit to":
            street, city = split_address(val)
            flag = _flag(street, vendor.get("address"), norm_text)
            where = f"{city} " if city else ""
            return f"Remit to: {where}[street masked; matches vendor master: {flag}]"
        if label == "Bank account":
            flag = _flag(val, vendor.get("bank_account"), norm_digits)
        else:
            flag = _flag(val, vendor.get("phone"), norm_digits)
        shown = DASH if val is None else _last4(val)
        return f"{label}: {shown} [matches vendor master: {flag}]"

    out = _LINE.sub(sub, text)
    for s in sorted({str(v) for v in sensitive_values if v and str(v).strip()},
                    key=len, reverse=True):
        out = re.sub(re.escape(s.strip()), "[masked]", out, flags=re.IGNORECASE)
    return out


def _sensitive_values(pool: ConnectionPool) -> tuple[dict[str, dict], set[str]]:
    with pool.connection() as conn:
        vendors = {r["vendor_id"]: r for r in conn.execute(
            "SELECT vendor_id, address, bank_account, phone FROM src_vendors")}
        employees = conn.execute(
            "SELECT name, address, bank_account, phone FROM src_employees").fetchall()
        sensitive: set[str] = set()
        for v in vendors.values():
            sensitive.update(x for x in (v["address"], v["bank_account"], v["phone"]) if x)
        for e in employees:
            sensitive.update(x for x in (e["name"], e["address"], e["bank_account"], e["phone"])
                             if x)
    return vendors, sensitive


def load_documents(pool: ConnectionPool, docs_dir: Path) -> int:
    """Verify, extract, redact and store every document in ``docs_dir/index.csv``.

    Every file's sha256 is checked first; any mismatch raises ``DocumentMismatch`` before
    anything is stored. Idempotent by ``doc_id``. Returns the number of documents loaded.
    """
    docs_dir = Path(docs_dir)
    index = pd.read_csv(docs_dir / "index.csv", dtype=str, keep_default_na=False)
    for rec in index.itertuples():
        data = (docs_dir / rec.file).read_bytes()
        if hashlib.sha256(data).hexdigest() != rec.sha256:
            raise DocumentMismatch(f"{rec.file} does not match the sha256 in index.csv")
    vendors, sensitive = _sensitive_values(pool)
    prepared = []
    for rec in index.itertuples():
        reader = PdfReader(docs_dir / rec.file)
        pages = [p.extract_text() or "" for p in reader.pages]
        remit = parse_remit("\n".join(pages))
        vendor = vendors.get(rec.vendor_id) if rec.vendor_id else None
        own = {v for v in remit.values() if v}
        own.update(v.rsplit(", ", 2)[0] for v in [remit["address"]] if v)
        extra = sensitive | own
        prepared.append((rec, remit, [redact_page(p, vendor, extra) for p in pages]))
    with pool.connection() as conn:
        for rec, remit, pages in prepared:
            conn.execute(
                "INSERT INTO documents (doc_id, payment_id, vendor_id, invoice_no, path, sha256,"
                " page_count, remit_address, remit_bank, remit_phone)"
                " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)"
                " ON CONFLICT (doc_id) DO UPDATE SET payment_id = EXCLUDED.payment_id,"
                " vendor_id = EXCLUDED.vendor_id, invoice_no = EXCLUDED.invoice_no,"
                " path = EXCLUDED.path, sha256 = EXCLUDED.sha256,"
                " page_count = EXCLUDED.page_count, remit_address = EXCLUDED.remit_address,"
                " remit_bank = EXCLUDED.remit_bank, remit_phone = EXCLUDED.remit_phone",
                (rec.doc_id, rec.payment_id, rec.vendor_id or None, rec.invoice_no or None,
                 str(docs_dir / rec.file), rec.sha256, len(pages),
                 remit["address"], remit["bank"], remit["phone"]),
            )
            conn.execute("DELETE FROM document_pages WHERE doc_id = %s", (rec.doc_id,))
            with conn.cursor() as cur:
                cur.executemany(
                    "INSERT INTO document_pages (doc_id, page, text) VALUES (%s,%s,%s)",
                    [(rec.doc_id, i, t) for i, t in enumerate(pages, start=1)],
                )
    return len(prepared)
