from __future__ import annotations

import dataclasses

from mcp_servers import docs

NOT_FOUND = {"error": "not_found", "detail": "No such record in this case's records"}


def test_list_documents_scope(world):
    f = world.dup_case()
    s = world.scope(f)
    pid = next(p for p in sorted(s.payment_ids) if _has_doc(world, p))
    res = docs.list_documents(world.pool, s, payment_id=pid)
    assert res["records"] and all(r["source_type"] == "document" for r in res["records"])
    assert {r["doc_id"] for r in res["records"]} <= s.doc_ids
    assert not any(k.startswith("remit") for r in res["records"] for k in r)
    foreign = world.scope(world.other_case(f))
    assert docs.list_documents(world.pool, s, payment_id=min(foreign.payment_ids)) == NOT_FOUND


def _has_doc(world, pid):
    with world.pool.connection() as conn:
        return conn.execute("SELECT 1 FROM documents WHERE payment_id = %s", (pid,)).fetchone()


def test_read_document_returns_redacted_text_only(world):
    f = world.dup_case()
    s = world.scope(f)
    doc_id = min(s.doc_ids)
    res = docs.read_document(world.pool, s, doc_id=doc_id)
    assert set(res) == {"source_type", "source_id", "payment_id", "vendor_id", "page_count",
                        "pages", "truncated"}
    assert res["source_type"] == "document" and res["source_id"] == doc_id
    with world.pool.connection() as conn:
        meta = conn.execute(
            "SELECT payment_id, vendor_id, page_count FROM documents WHERE doc_id = %s", (doc_id,)
        ).fetchone()
    assert (res["payment_id"], res["vendor_id"], res["page_count"]) == (
        meta["payment_id"], meta["vendor_id"], meta["page_count"])
    with world.pool.connection() as conn:
        stored = conn.execute(
            "SELECT page, text FROM document_pages WHERE doc_id = %s ORDER BY page", (doc_id,)
        ).fetchall()
        remit = conn.execute(
            "SELECT remit_address, remit_bank, remit_phone FROM documents WHERE doc_id = %s",
            (doc_id,),
        ).fetchone()
    assert res["pages"] == [{"page": r["page"], "text": r["text"]} for r in stored]
    blob = repr(res)
    for v in remit.values():
        if v:
            assert v not in blob
    foreign = world.scope(world.other_case(f))
    assert docs.read_document(world.pool, s, doc_id=min(foreign.doc_ids)) == NOT_FOUND
    assert docs.read_document(world.pool, s, doc_id="nope") == NOT_FOUND


def test_read_document_truncates_at_30000_chars(world):
    s = world.scope(world.dup_case())
    doc_id = min(s.doc_ids)
    with world.pool.connection() as conn:
        conn.execute("UPDATE document_pages SET text = %s WHERE doc_id = %s AND page = 1",
                     ("x" * 40000, doc_id))
    res = docs.read_document(world.pool, s, doc_id=doc_id)
    assert res["truncated"] and sum(len(p["text"]) for p in res["pages"]) == 30000


def test_list_documents_is_itself_a_citable_record_even_when_empty(world):
    # "No documents are on file for P..." needs a record that says so.
    f = world.dup_case()
    s = world.scope(f)
    for pid in sorted(s.payment_ids):
        res = docs.list_documents(world.pool, s, payment_id=pid)
        assert res["source_type"] == "payment"
        assert res["source_id"] == f"documents:{pid}"
        assert res["payment_id"] == pid
        assert res["doc_ids"] == [r["doc_id"] for r in res["records"]]
        assert res["total"] == len(res["doc_ids"])
    empty = dataclasses.replace(s, doc_ids=frozenset())
    res = docs.list_documents(world.pool, empty, payment_id=min(s.payment_ids))
    assert res["doc_ids"] == [] and res["total"] == 0 and res["records"] == []
