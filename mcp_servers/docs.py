"""Read-only, case-scoped invoice document tools.

Only redacted ``document_pages.text`` is ever returned; the sensitive ``remit_*`` columns of
``documents`` are never selected. Run: ``python -m mcp_servers.docs --port N``.
"""

from __future__ import annotations

from mcp_servers.ledger import MAX_RECORDS, not_found
from mcp_servers.scope import Scope

MAX_CHARS = 30_000
DEFAULT_PORT = 8713


def list_documents(pool, scope: Scope, *, payment_id: str) -> dict:
    if payment_id not in scope.payment_ids:
        return not_found()
    with pool.connection() as conn:
        rows = conn.execute(
            "SELECT doc_id, payment_id, vendor_id, invoice_no, page_count FROM documents"
            " WHERE payment_id = %s AND doc_id = ANY(%s) ORDER BY doc_id",
            (payment_id, sorted(scope.doc_ids)),
        ).fetchall()
    shown = rows[:MAX_RECORDS]
    # The listing is itself a citable record (like the ledger's query listings), so a claim
    # that a payment has no documents on file, or how many it has, can cite it.
    return {
        "source_type": "payment",
        "source_id": f"documents:{payment_id}",
        "payment_id": payment_id,
        "doc_ids": [r["doc_id"] for r in shown],
        "records": [
            {
                "source_type": "document",
                "source_id": r["doc_id"],
                "doc_id": r["doc_id"],
                "payment_id": r["payment_id"],
                "vendor_id": r["vendor_id"],
                "invoice_no": r["invoice_no"],
                "page_count": r["page_count"],
            }
            for r in shown
        ],
        "total": len(rows),
        "truncated": len(rows) > MAX_RECORDS,
    }


def read_document(pool, scope: Scope, *, doc_id: str) -> dict:
    if doc_id not in scope.doc_ids:
        return not_found()
    with pool.connection() as conn:
        meta = conn.execute(
            "SELECT payment_id, vendor_id, page_count FROM documents WHERE doc_id = %s", (doc_id,)
        ).fetchone()
        rows = conn.execute(
            "SELECT page, text FROM document_pages WHERE doc_id = %s ORDER BY page", (doc_id,)
        ).fetchall()
    if meta is None:
        return not_found()
    pages, used, truncated = [], 0, False
    for r in rows:
        room = MAX_CHARS - used
        if room <= 0:
            truncated = True
            break
        text = r["text"]
        if len(text) > room:
            text, truncated = text[:room], True
        pages.append({"page": r["page"], "text": text})
        used += len(text)
    return {
        "source_type": "document",
        "source_id": doc_id,
        "payment_id": meta["payment_id"],  # which payment and vendor the document belongs to
        "vendor_id": meta["vendor_id"],
        "page_count": meta["page_count"],
        "pages": pages,
        "truncated": truncated,
    }


TOOLS = {"list_documents": list_documents, "read_document": read_document}


if __name__ == "__main__":
    from mcp_servers.common import run_main

    run_main("docs", TOOLS, DEFAULT_PORT)
