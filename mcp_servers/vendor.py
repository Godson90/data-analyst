"""Read-only, case-scoped vendor tools. Comparisons and masking happen here, in code.

Bank accounts, addresses, phones, TINs and employee names are read only to be compared or
masked; the model receives match flags and last-4 digits at most. Run:
``python -m mcp_servers.vendor --port N``.
"""

from __future__ import annotations

from db.documents import _flag, _last4, split_address
from detection.normalize import norm_digits, norm_text
from mcp_servers.ledger import not_found
from mcp_servers.scope import Scope

DEFAULT_PORT = 8712
CITY_STATE = "Capitol City, ST"

# (field, normaliser): same fields and normalisers as api.evidence.EvidenceIndex VEND_EMP
_FIELDS = (("address", norm_text), ("bank_account", norm_digits), ("phone", norm_digits))


def _mask(value: str | None) -> str | None:
    return None if norm_digits(value) is None else _last4(value)


def vendor_record(pool, scope: Scope, *, vendor_id: str) -> dict:
    if vendor_id not in scope.vendor_ids:
        return not_found()
    with pool.connection() as conn:
        v = conn.execute(
            "SELECT vendor_id, name, tin, address, bank_account, phone FROM src_vendors"
            " WHERE vendor_id = %s",
            (vendor_id,),
        ).fetchone()
    if v is None:
        return not_found()
    return {
        "source_type": "vendor",
        "source_id": v["vendor_id"],
        "vendor_id": v["vendor_id"],
        "name": v["name"],
        "tin": _mask(v["tin"]),
        "bank_account": _mask(v["bank_account"]),
        "phone": _mask(v["phone"]),
        "address": {"on_file": norm_text(v["address"]) is not None},
    }


def exclusion_check(pool, scope: Scope, *, vendor_id: str) -> dict:
    """Whether the vendor is on an exclusion list: TIN match first, then name."""
    if vendor_id not in scope.vendor_ids:
        return not_found()
    with pool.connection() as conn:
        v = conn.execute(
            "SELECT name, tin FROM src_vendors WHERE vendor_id = %s", (vendor_id,)
        ).fetchone()
        if v is None:
            return not_found()
        rows = conn.execute(
            "SELECT row_no, source, name, tin, excluded_on FROM src_exclusions ORDER BY row_no"
        ).fetchall()
    out = {"source_type": "exclusion", "source_id": vendor_id, "listed": False}
    vtin, vname = norm_digits(v["tin"]), norm_text(v["name"])
    hit = basis = None
    if vtin is not None:
        hit = next((r for r in rows if norm_digits(r["tin"]) == vtin), None)
        basis = "tin"
    if hit is None and vname is not None:
        hit = next((r for r in rows if norm_text(r["name"]) == vname), None)
        basis = "name"
    if hit is None:
        return out
    out.update(listed=True, source=hit["source"], listed_name=hit["name"], basis=basis)
    if hit["excluded_on"] is not None:
        out["excluded_on"] = str(hit["excluded_on"])
    return out


def employee_match(pool, scope: Scope, *, vendor_id: str) -> dict:
    """Which in-scope employees share a bank account, address or phone with the vendor."""
    if vendor_id not in scope.vendor_ids:
        return not_found()
    with pool.connection() as conn:
        v = conn.execute(
            "SELECT address, bank_account, phone FROM src_vendors WHERE vendor_id = %s",
            (vendor_id,),
        ).fetchone()
        if v is None:
            return not_found()
        emps = conn.execute(
            "SELECT employee_id, address, bank_account, phone FROM src_employees"
            " WHERE employee_id = ANY(%s) ORDER BY employee_id",
            (sorted(scope.employee_ids),),
        ).fetchall()
    matches = [
        {"employee_id": e["employee_id"], "match_type": f, "match": True}
        for e in emps
        for f, norm in _FIELDS
        if norm(v[f]) is not None and norm(v[f]) == norm(e[f])
    ]
    return {"source_type": "employee_match", "source_id": vendor_id, "matches": matches}


def compare_remit_to(pool, scope: Scope, *, doc_id: str) -> dict:
    """Invoice remit-to bank, address and phone against the vendor master (flags + masks only)."""
    if doc_id not in scope.doc_ids:
        return not_found()
    with pool.connection() as conn:
        d = conn.execute(
            "SELECT vendor_id, remit_address, remit_bank, remit_phone FROM documents"
            " WHERE doc_id = %s",
            (doc_id,),
        ).fetchone()
        if d is None:
            return not_found()
        v = None
        if d["vendor_id"]:
            v = conn.execute(
                "SELECT address, bank_account, phone FROM src_vendors WHERE vendor_id = %s",
                (d["vendor_id"],),
            ).fetchone()

    def flag(invoice: str | None, field: str, norm) -> bool | None:
        return None if v is None else _flag(invoice, v[field], norm) == "yes"

    street, city = split_address(d["remit_address"])
    fields = [
        {
            "field": "remit_to_bank",
            "matches_vendor_master": flag(d["remit_bank"], "bank_account", norm_digits),
            "masked": _mask(d["remit_bank"]),
        },
        {
            "field": "remit_to_address",
            "matches_vendor_master": flag(street, "address", norm_text),
            "masked": CITY_STATE if city == CITY_STATE else None,
        },
        {
            "field": "remit_to_phone",
            "matches_vendor_master": flag(d["remit_phone"], "phone", norm_digits),
            "masked": _mask(d["remit_phone"]),
        },
    ]
    return {"source_type": "vendor", "source_id": f"remit:{doc_id}", "fields": fields}


TOOLS = {
    "vendor_record": vendor_record,
    "exclusion_check": exclusion_check,
    "employee_match": employee_match,
    "compare_remit_to": compare_remit_to,
}


if __name__ == "__main__":
    from mcp_servers.common import run_main

    run_main("vendor", TOOLS, DEFAULT_PORT)
