"""Deterministic grounding: a claim is shown as fact only if code verified its citations."""

from __future__ import annotations

import re
from collections.abc import Callable
from decimal import Decimal
from typing import Any

from agents.conclusion import CONCLUSION_NOTE, states_conclusion
from agents.dossier import Citation, Claim, Section
from api.audit import canonical_json
from api.cases import finding_from_json
from detection.language import AccusatoryLanguageError, assert_neutral
from detection.models import Finding

WITHHELD = "This section was withheld because its draft did not meet the neutral-language rule."


def _collapse(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def canonical_source_id(source_type: str, source_id: str) -> str:
    """``source_id`` without a leading ``<source_type>:`` (the ledger returns "payment:P1",
    while findings and tool arguments say "P1"; both name the same record). Only the
    citation's own type is dropped, so "remit:D1" (type vendor) is kept as it is."""
    return source_id.removeprefix(f"{source_type}:")


FINDING_SOURCE = ("finding", "case")
"""The case's own finding (rule id, reason, evidence ids, amount at risk), as agents cite it.
It is the deterministic rule's output, so a claim about what the rule flagged can rest on it."""


def finding_record(f: Finding) -> dict:
    """The only case data sent to a model, and the text of the finding source: never notes."""
    return {
        "rule_id": f.rule_id,
        "reason": f.reason,
        "evidence_ids": list(f.evidence_ids),
        "amount_at_risk": str(f.amount_at_risk),
    }


class SourceIndex:
    def __init__(self) -> None:
        self._items: dict[tuple[str, str, int | None], str] = {}

    @staticmethod
    def _key(source_type: str, source_id: str, page: int | None) -> tuple[str, str, int | None]:
        return (source_type, canonical_source_id(source_type, source_id), page)

    def add(self, source_type: str, source_id: str, page: int | None, text: str) -> None:
        """A later record for the same source adds to the earlier text instead of replacing it
        (list_documents' metadata must survive read_document's page-less entry)."""
        key = self._key(source_type, source_id, page)
        old = self._items.get(key)
        self._items[key] = text if old is None or text in old else f"{old}\n{text}"

    def add_finding(self, finding: dict) -> None:
        self.add(*FINDING_SOURCE, None, canonical_json(finding).decode("utf-8"))

    def has(self, c: Citation) -> bool:
        return self._key(c.source_type, c.source_id, c.page) in self._items

    def text(self, c: Citation) -> str | None:
        return self._items.get(self._key(c.source_type, c.source_id, c.page))

    def _add_record(self, rec: dict) -> None:
        stype, sid = str(rec["source_type"]), str(rec["source_id"])
        pages = rec.get("pages") if stype == "document" else None
        if isinstance(pages, list):
            for p in pages:
                if isinstance(p, dict) and isinstance(p.get("page"), int):
                    self.add(stype, sid, p["page"], str(p.get("text", "")))
            rec = {k: v for k, v in rec.items() if k != "pages"}
        self.add(stype, sid, None, canonical_json(rec).decode("utf-8"))

    def _walk(self, node: Any) -> None:
        if isinstance(node, dict):
            if "source_type" in node and "source_id" in node:
                self._add_record(node)
            for v in node.values():
                if v is not node:
                    self._walk(v)
        elif isinstance(node, list):
            for v in node:
                self._walk(v)

    @classmethod
    def from_run(cls, pool, run_id) -> SourceIndex:
        """The run's successful tool results plus its case's finding (the Critic and the eval
        judge both read sources from here)."""
        idx = cls()
        with pool.connection() as conn:
            case = conn.execute(
                "SELECT c.finding FROM agent_runs r JOIN cases c USING (case_id)"
                " WHERE r.run_id = %s", (run_id,),
            ).fetchone()
            rows = conn.execute(
                "SELECT response FROM agent_steps WHERE run_id = %s AND kind = 'tool'"
                " AND outcome = '200' ORDER BY seq",
                (run_id,),
            ).fetchall()
        for r in rows:
            resp = r["response"]
            if isinstance(resp, dict) and "error" in resp:
                continue
            idx._walk(resp)
        if case is not None:
            idx.add_finding(finding_record(finding_from_json(case["finding"])))
        return idx


_ID = re.compile(
    r"(?<![\w-])(?:P\d{6}|V\d{5}|D\d{5}|E\d{5}|PO\d{6}|INV-\d{5,}"
    r"|(?:SAM|OIG-LEIE|STATE-DEBAR):\d+)(?!\w)"
)
"""Record ids a claim can name: payments, vendors, documents, employees, purchase orders,
invoice numbers and exclusion entries (scripts/synth.py, scripts/synth_docs.py)."""

_GROUPED = r"(?:\d{1,3}(?:,\d{3})+|\d+)"
_AMOUNT = re.compile(
    rf"(?<![\w.,]){_GROUPED}\.\d{{2}}(?![\d%])"  # 1,893.56 or $1893.56 (the $ is outside)
    rf"|(?<=\$){_GROUPED}(?![\d%]|[.,]\d)"  # $500 or $5,000
)
"""Money a claim states. Dates, counts, page numbers and percentages are not amounts."""
_NUMBER = re.compile(r"(?<![\w.])\d{1,3}(?:,\d{3})+(?:\.\d+)?|(?<![\w.])\d+(?:\.\d+)?")
_MAX_SUMS = 50_000
_CENT = Decimal("0.01")


def _dec(s: str) -> Decimal:
    return Decimal(s.replace(",", "")).quantize(_CENT)


def _derivable(values: list[Decimal]) -> set[Decimal]:
    """Amounts a claim may state from these record values: a value itself, the difference of
    two, a sum of several money values, such a sum's difference from a money value, or a
    money value times a whole quantity."""
    money = [v for v in values if v != v.to_integral_value()]
    out = set(values)
    out |= {abs(a - b) for a in values for b in values}
    sums: set[Decimal] = {Decimal(0)}
    for v in money:
        if len(sums) > _MAX_SUMS:
            break
        sums |= {s + v for s in sums}
    out |= sums
    if len(sums) * len(money) <= _MAX_SUMS:  # e.g. line items' sum minus the printed total
        out |= {abs(t - m) for t in sums for m in money}
    qty = [v for v in values if v == v.to_integral_value() and 0 < v <= 1000]
    out |= {q * m for q in qty for m in money}
    return {v.quantize(_CENT) for v in out}


def _cited_text(c: Claim, sources: SourceIndex) -> str:
    return "\n".join(f"{x.source_id}\n{sources.text(x) or ''}" for x in c.citations)


_INVOICE_NO = re.compile(
    r"\binvoice(?:\s+(?:number|no\.?|#))?\s+(\d{4,})(?![\w.,]\d|\w)", re.IGNORECASE
)
"""A bare invoice number (some invoices are numbered "112726", not "INV-00112726"), which
only its wording ("invoice 112726", "invoice number 112726") marks as an id."""


def _unnamed_ids(c: Claim, cited: str) -> list[str]:
    named = dict.fromkeys([*_ID.findall(c.text), *_INVOICE_NO.findall(c.text)])
    return [i for i in named if not re.search(rf"(?<![\w-]){re.escape(i)}(?!\w)", cited)]


def _underived_amounts(c: Claim, cited: str) -> list[str]:
    stated = list(dict.fromkeys(_AMOUNT.findall(c.text)))
    if not stated:
        return []
    allowed = _derivable([_dec(n) for n in _NUMBER.findall(cited)])
    return [a for a in stated if _dec(a) not in allowed]


def _failure(c: Claim, sources: SourceIndex) -> str | None:
    if not c.citations:
        return "the claim has no citations"
    for cit in c.citations:
        if not sources.has(cit):
            if cit.source_type == "document" and cit.page is not None:
                return f"unknown source {cit.source_type} {cit.source_id} page {cit.page}"
            return f"unknown source {cit.source_type} {cit.source_id}"
        if cit.quote is not None:
            if not _collapse(cit.quote):
                return "empty quote"
            if cit.source_type == "document" and cit.page is None:
                return "a quote from a document needs a page"
            if _collapse(cit.quote) not in _collapse(sources.text(cit) or ""):
                return f"quote not found in {cit.source_type} {cit.source_id}"
    cited = _cited_text(c, sources)
    ids = _unnamed_ids(c, cited)
    if ids:
        return f"it names {', '.join(ids)}, which no cited record contains"
    amounts = _underived_amounts(c, cited)
    if amounts:
        return (f"it states {', '.join(amounts)}, which the cited records neither contain"
                " nor add up to")
    return None


def check_claims(claims: list[Claim], sources: SourceIndex) -> list[Claim]:
    ids = [c.id for c in claims]
    if len(set(ids)) != len(ids):
        raise ValueError("claim ids must be unique within a dossier")
    out = []
    for c in claims:
        reason = _failure(c, sources)
        if reason is None:
            out.append(c.model_copy(update={"checked": True, "status": "unsupported"}))
        else:
            out.append(
                c.model_copy(
                    update={
                        "status": "unsupported",
                        "checked": False,
                        "critic_note": f"Not supported by the records: {reason}",
                    }
                )
            )
    return out


def apply_verdicts(
    claims: list[Claim], verdicts: dict[str, tuple[str, str | None]]
) -> list[Claim]:
    out = []
    for c in claims:
        v = verdicts.get(c.id)
        if v is None:
            out.append(c.model_copy(update={"status": "unsupported"}))
            continue
        status, note = v
        if status == "supported" and not c.checked:
            status, note = "unsupported", c.critic_note or note
        out.append(c.model_copy(update={"status": status, "critic_note": note}))
    return out


def scrub_conclusions(claims: list[Claim]) -> list[Claim]:
    """A disposition is the auditor's decision. A claim whose text states one is removed; a
    critic note that states one is dropped (the claim's status is unchanged)."""
    out = []
    for c in claims:
        if states_conclusion(c.text):
            c = c.model_copy(update={"status": "removed", "critic_note": CONCLUSION_NOTE})
        elif c.critic_note and states_conclusion(c.critic_note):
            c = c.model_copy(update={"critic_note": None})
        out.append(c)
    return out


def _violates(section: Section) -> bool:
    try:
        for c in section.claims:
            assert_neutral(c.text)
            if c.critic_note:
                assert_neutral(c.critic_note)
    except AccusatoryLanguageError:
        return True
    return False


def guard_section(
    section: Section, regenerate: Callable[[Section], Section]
) -> tuple[Section, bool]:
    """Neutral-language guard. Claims of a regenerated section are reset to unsupported and
    unchecked: a caller wanting verified claims must re-run check_claims and the Critic."""
    if not _violates(section):
        return section, False
    retry = regenerate(section)
    if not _violates(retry):
        reset = [
            c.model_copy(
                update={
                    "checked": False,
                    "status": "unsupported",
                    "critic_note": "Reworded for neutral language; not re-verified",
                }
            )
            for c in retry.claims
        ]
        return retry.model_copy(update={"claims": scrub_conclusions(reset)}), False
    return Section(name=section.name, claims=[], placeholder=WITHHELD), True
