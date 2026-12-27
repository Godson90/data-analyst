from __future__ import annotations

import json

from detection.normalize import norm_digits, norm_text
from mcp_servers import vendor

NOT_FOUND = {"error": "not_found", "detail": "No such record in this case's records"}


def _finding(world, rule_id):
    return next(f for f in world.findings if f.rule_id == rule_id)


def _rows(world, sql, args=()):
    with world.pool.connection() as conn:
        return conn.execute(sql, args).fetchall()


def _leaks(blob: str, values) -> list[str]:
    """Raw and normalised forms of any sensitive value that appears in ``blob``."""
    low = blob.lower()
    bad = []
    for v in values:
        if not v or not str(v).strip():
            continue
        for form in {str(v), norm_digits(v), norm_text(v)}:
            if form and len(form) >= 5 and form.lower() in low:
                bad.append(form)
    return bad


def _vendor_sensitive(world):
    return [
        x
        for r in _rows(world, "SELECT name, tin, address, bank_account, phone FROM src_vendors")
        for x in (r["tin"], r["address"], r["bank_account"], r["phone"])
    ]


def _employee_sensitive(world):
    return [
        x
        for r in _rows(world, "SELECT name, address, bank_account, phone FROM src_employees")
        for x in (r["name"], r["address"], r["bank_account"], r["phone"])
    ]


def test_vendor_record_masks_all_sensitive_fields(world):
    s = world.scope(world.dup_case())
    vid = min(s.vendor_ids)
    res = vendor.vendor_record(world.pool, s, vendor_id=vid)
    row = _rows(world, "SELECT * FROM src_vendors WHERE vendor_id = %s", (vid,))[0]
    assert res["source_type"] == "vendor" and res["source_id"] == vid
    assert res["vendor_id"] == vid and res["name"] == row["name"]
    assert set(res) == {
        "source_type", "source_id", "vendor_id", "name", "tin", "bank_account", "phone", "address",
    }
    for key in ("tin", "bank_account", "phone"):
        d = norm_digits(row[key])
        assert res[key] == (None if d is None else "\u2026" + d[-4:])
    assert res["address"] == {"on_file": row["address"] is not None}
    blob = json.dumps(res, ensure_ascii=False)
    sensitive = [row[k] for k in ("tin", "address", "bank_account", "phone")]
    assert _leaks(blob, sensitive) == []
    # also no full value from any vendor row
    assert _leaks(blob, _vendor_sensitive(world)) == []


def test_employee_match_never_contains_name(world):
    f = _finding(world, "VEND_EMP")
    s = world.scope(f)
    vid = min(s.vendor_ids)
    res = vendor.employee_match(world.pool, s, vendor_id=vid)
    assert res["source_type"] == "employee_match" and res["source_id"] == vid
    assert res["matches"] and res["employees_checked"] > 0
    for m in res["matches"]:
        assert set(m) == {"employee_id", "match_type", "match"}
        assert m["match"] is True and m["employee_id"] in s.employee_ids
        assert m["match_type"] in {"bank_account", "address", "phone"}
    blob = json.dumps(res, ensure_ascii=False)
    assert _leaks(blob, _employee_sensitive(world) + _vendor_sensitive(world)) == []
    for r in _rows(world, "SELECT name FROM src_employees"):
        assert r["name"] not in blob


def test_employee_match_empty_when_none(world):
    s = world.scope(world.dup_case())
    res = vendor.employee_match(world.pool, s, vendor_id=min(s.vendor_ids))
    n = _rows(world, "SELECT count(*) AS n FROM src_employees")[0]["n"]
    assert n > 0
    assert res == {
        "source_type": "employee_match",
        "source_id": min(s.vendor_ids),
        "matches": [],
        "employees_checked": n,
        "fields_compared": ["address", "bank_account", "phone"],
    }
    blob = json.dumps(res, ensure_ascii=False)
    assert _leaks(blob, _employee_sensitive(world)) == []


def test_exclusion_check_matches_evidence_basis(world):
    from api.evidence import EvidenceIndex

    f = _finding(world, "EXCL_MATCH")
    s = world.scope(f)
    vid = min(s.vendor_ids)
    expected = EvidenceIndex.from_db(world.pool).evidence(f)["exclusion"]
    res = vendor.exclusion_check(world.pool, s, vendor_id=vid)
    assert res["source_type"] == "exclusion" and res["source_id"] == vid
    assert res["listed"] is True
    assert res["source"] == expected["source"]
    assert res["listed_name"] == expected["listed_name"]
    assert res["basis"] == expected["basis"]
    assert set(res) <= {
        "source_type", "source_id", "listed", "source", "listed_name", "basis", "excluded_on",
    }
    blob = json.dumps(res, ensure_ascii=False)
    tin = _rows(world, "SELECT tin FROM src_vendors WHERE vendor_id = %s", (vid,))[0]["tin"]
    assert _leaks(blob, [tin]) == []


def test_exclusion_check_not_listed(world):
    s = world.scope(world.dup_case())
    vid = min(s.vendor_ids)
    res = vendor.exclusion_check(world.pool, s, vendor_id=vid)
    assert res == {"source_type": "exclusion", "source_id": vid, "listed": False}


def _doc_with_remit_mismatch(world, s):
    for r in _rows(
        world,
        "SELECT d.doc_id, d.remit_bank, v.bank_account FROM documents d"
        " JOIN src_vendors v ON v.vendor_id = d.vendor_id WHERE d.doc_id = ANY(%s)"
        " ORDER BY d.doc_id",
        (sorted(s.doc_ids),),
    ):
        if norm_digits(r["remit_bank"]) != norm_digits(r["bank_account"]):
            return r["doc_id"]
    return None


def test_compare_remit_to_flags_mismatch_for_remit_to_mismatch_doc(world):
    doc_id = s = None
    for f in world.findings:
        cand = world.scope(f)
        doc_id = _doc_with_remit_mismatch(world, cand)
        if doc_id:
            s = cand
            break
    assert doc_id, "synthetic world has no remit_to_mismatch document in scope"
    res = vendor.compare_remit_to(world.pool, s, doc_id=doc_id)
    assert res["source_type"] == "vendor" and res["source_id"] == f"remit:{doc_id}"
    meta = _rows(world, "SELECT payment_id, vendor_id FROM documents WHERE doc_id = %s",
                 (doc_id,))[0]
    assert (res["doc_id"], res["payment_id"], res["vendor_id"]) == (
        doc_id, meta["payment_id"], meta["vendor_id"])
    fields = {x["field"]: x for x in res["fields"]}
    assert set(fields) == {"remit_to_bank", "remit_to_address", "remit_to_phone"}
    assert fields["remit_to_bank"]["matches_vendor_master"] is False
    doc = _rows(world, "SELECT * FROM documents WHERE doc_id = %s", (doc_id,))[0]
    assert fields["remit_to_bank"]["masked"] == "\u2026" + norm_digits(doc["remit_bank"])[-4:]
    assert fields["remit_to_phone"]["matches_vendor_master"] is True
    for x in fields.values():
        assert set(x) == {"field", "matches_vendor_master", "masked"}
    assert fields["remit_to_address"]["masked"] in ("Capitol City, ST", None)
    blob = json.dumps(res, ensure_ascii=False)
    sensitive = (
        [doc["remit_address"], doc["remit_bank"], doc["remit_phone"]]
        + [doc["remit_address"].rsplit(", ", 2)[0]]
        + _vendor_sensitive(world)
        + _employee_sensitive(world)
    )
    assert _leaks(blob, sensitive) == []


def test_compare_remit_to_clean_doc_matches(world):
    s = world.scope(world.dup_case())
    for doc_id in sorted(s.doc_ids):
        if _doc_with_remit_mismatch(world, type("S", (), {"doc_ids": {doc_id}})) is None:
            res = vendor.compare_remit_to(world.pool, s, doc_id=doc_id)
            assert all(x["matches_vendor_master"] is True for x in res["fields"])
            return
    raise AssertionError("no clean doc found")


def test_vendor_outside_scope_not_found(world):
    f = world.dup_case()
    s = world.scope(f)
    foreign = world.scope(world.other_case(f))
    fv = min(foreign.vendor_ids)
    assert vendor.vendor_record(world.pool, s, vendor_id=fv) == NOT_FOUND
    assert vendor.exclusion_check(world.pool, s, vendor_id=fv) == NOT_FOUND
    assert vendor.employee_match(world.pool, s, vendor_id=fv) == NOT_FOUND
    assert vendor.compare_remit_to(world.pool, s, doc_id=min(foreign.doc_ids)) == NOT_FOUND
    assert vendor.vendor_record(world.pool, s, vendor_id="nope") == NOT_FOUND
    assert vendor.compare_remit_to(world.pool, s, doc_id="nope") == NOT_FOUND
