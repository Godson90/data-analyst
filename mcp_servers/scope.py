"""What one case's agent run may read, derived from the case's finding evidence ids.

Payment evidence ids are bare (``P000123``); other evidence is prefixed ``vendor:``,
``employee:`` or ``exclusion:``. Scope is computed in code from the stored finding, never
from anything the model supplies.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

_PREFIXES = ("vendor:", "employee:", "exclusion:")


class UnknownCase(KeyError):
    pass


@dataclass(frozen=True)
class Scope:
    case_id: str
    payment_ids: frozenset[str]
    vendor_ids: frozenset[str]
    employee_ids: frozenset[str]
    doc_ids: frozenset[str]
    first_pay_date: date | None = None
    last_pay_date: date | None = None


def parse_date(value: object) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def load_scope(pool, case_id: str) -> Scope:
    with pool.connection() as conn:
        row = conn.execute("SELECT finding FROM cases WHERE case_id = %s", (case_id,)).fetchone()
    if row is None:
        raise UnknownCase(case_id)
    evidence_ids = row["finding"]["evidence_ids"]
    payment_ids: set[str] = set()
    vendor_ids: set[str] = set()
    employee_ids: set[str] = set()
    for e in evidence_ids:
        if e.startswith("vendor:"):
            vendor_ids.add(e[len("vendor:"):])
        elif e.startswith("employee:"):
            employee_ids.add(e[len("employee:"):])
        elif not e.startswith(_PREFIXES):
            payment_ids.add(e)
    dates: list[date] = []
    doc_ids: set[str] = set()
    with pool.connection() as conn:
        if payment_ids:
            ids = sorted(payment_ids)
            for r in conn.execute(
                "SELECT vendor_id, pay_date FROM src_payments WHERE payment_id = ANY(%s)", (ids,)
            ):
                if r["vendor_id"]:
                    vendor_ids.add(r["vendor_id"])
                d = parse_date(r["pay_date"])
                if d is not None:
                    dates.append(d)
            doc_ids = {
                r["doc_id"]
                for r in conn.execute(
                    "SELECT doc_id FROM documents WHERE payment_id = ANY(%s)", (ids,)
                )
            }
    return Scope(
        case_id=case_id,
        payment_ids=frozenset(payment_ids),
        vendor_ids=frozenset(vendor_ids),
        employee_ids=frozenset(employee_ids),
        doc_ids=frozenset(doc_ids),
        first_pay_date=min(dates) if dates else None,
        last_pay_date=max(dates) if dates else None,
    )
