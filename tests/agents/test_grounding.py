from __future__ import annotations

import json
import uuid
from decimal import Decimal

import pytest

from agents.conclusion import CONCLUSION_NOTE
from agents.dossier import Citation, Claim, Dossier, Section, claims_schema
from agents.grounding import SourceIndex, apply_verdicts, check_claims, guard_section
from api.cases import CaseStore
from detection.models import Finding


def idx() -> SourceIndex:
    s = SourceIndex()
    s.add("payment", "P1", None, '{"amount":"10.00","note":"paid  on\nMonday"}')
    s.add("document", "D1", 2, "Total due:   $10.00\nNet 30")
    s.add("document", "D1", None, '{"source_id":"D1"}')
    return s


def claim(cid="c1", cites=None, text="Payment recorded.", **kw) -> Claim:
    return Claim(id=cid, text=text, citations=cites if cites is not None else [], **kw)


def test_claim_without_citation_unsupported():
    out = check_claims([claim()], idx())[0]
    assert out.status == "unsupported" and out.checked is False
    assert out.critic_note.startswith("Not supported by the records: ")


def test_unknown_source_unsupported():
    out = check_claims([claim(cites=[Citation(source_type="payment", source_id="NOPE")])], idx())[0]
    assert not out.checked and out.status == "unsupported"
    assert out.critic_note.startswith("Not supported by the records: ")


def test_valid_claim_checked_and_inputs_not_mutated():
    c = claim(cites=[Citation(source_type="payment", source_id="P1")])
    out = check_claims([c], idx())
    assert out[0].checked is True and c.checked is False and out[0] is not c


def test_quote_must_appear_verbatim_whitespace_collapsed():
    ok = Citation(source_type="document", source_id="D1", page=2, quote="Total due: $10.00 Net 30")
    bad = Citation(source_type="document", source_id="D1", page=2, quote="total due: $10.00")
    nopage = Citation(source_type="document", source_id="D1", quote="Total")
    res = check_claims([claim("a", [ok]), claim("b", [bad]), claim("c", [nopage])], idx())
    assert [r.checked for r in res] == [True, False, False]
    assert "a quote from a document needs a page" in res[2].critic_note
    assert [r.id for r in res] == ["a", "b", "c"]


def test_document_without_page_or_quote_points_at_document():
    c = claim(cites=[Citation(source_type="document", source_id="D1")])
    assert check_claims([c], idx())[0].checked


def test_duplicate_claim_ids_rejected():
    with pytest.raises(ValueError):
        check_claims([claim("x"), claim("x")], idx())


def test_critic_cannot_promote_unchecked_claim():
    c = claim("c1")  # unchecked
    out = apply_verdicts([c], {"c1": ("supported", "looks fine")})[0]
    assert out.status == "unsupported"


def test_critic_can_lower_and_remove():
    c = claim("c1", checked=True)
    d = claim("c2", checked=True)
    e = claim("c3")  # unchecked
    out = apply_verdicts([c, d, e], {
        "c1": ("supported", None), "c2": ("unsupported", "weak"), "c3": ("removed", "drop")})
    assert [o.status for o in out] == ["supported", "unsupported", "removed"]
    assert out[1].critic_note == "weak"


def test_missing_verdict_is_unsupported():
    out = apply_verdicts([claim("c1", checked=True)], {})[0]
    assert out.status == "unsupported"


def test_language_violation_regenerates_once_then_placeholder():
    bad = Section(name="Summary", claims=[claim(text="This is fraud.")])
    calls = []

    def regen(s):
        calls.append(s)
        return bad

    out, withheld = guard_section(bad, regen)
    assert withheld is True and len(calls) == 1
    assert out.name == "Summary" and out.claims == [] and "withheld" in out.placeholder

    good = Section(name="Summary", claims=[claim(text="Payment recorded.")])
    out, withheld = guard_section(bad, lambda s: good)
    assert out.claims[0].text == "Payment recorded." and withheld is False


def test_regenerated_section_claims_are_unsupported():
    bad = Section(name="Summary", claims=[claim(text="This is fraud.")])
    forged = Claim.model_construct(id="z", text="Payment recorded.", citations=[],
                                   status="supported", checked=True, critic_note=None)
    out, withheld = guard_section(bad, lambda s: Section(name="Summary", claims=[forged]))
    c = out.claims[0]
    assert not withheld and (c.status, c.checked) == ("unsupported", False)
    assert c.critic_note == "Reworded for neutral language; not re-verified"


def test_claim_cannot_be_supported_unchecked():
    with pytest.raises(ValueError):
        Claim(id="a", text="t", status="supported")
    with pytest.raises(ValueError):
        Claim.model_validate({"id": "a", "text": "t", "status": "supported", "checked": False})
    Claim(id="a", text="t", status="supported", checked=True)


def test_check_claims_never_returns_supported():
    c = Claim(id="a", text="t", status="supported", checked=True,
              citations=[Citation(source_type="payment", source_id="P1")])
    out = check_claims([c], idx())[0]
    assert out.checked is True and out.status == "unsupported"


def test_empty_quote_unsupported():
    for q in ("", "   \n"):
        cit = Citation(source_type="payment", source_id="P1", quote=q)
        out = check_claims([claim(cites=[cit])], idx())[0]
        assert not out.checked and "empty quote" in out.critic_note


def test_critic_note_checked_by_guard():
    s = Section(name="Summary", claims=[claim(critic_note="looks like theft")])
    _, withheld = guard_section(s, lambda x: x)
    assert withheld is True


def test_quote_with_banned_word_does_not_trip_guard():
    cit = Citation(source_type="document", source_id="D1", page=1, quote="fraud policy")
    s = Section(name="Summary", claims=[claim(cites=[cit])])
    out, withheld = guard_section(s, lambda x: pytest.fail("no regen"))
    assert withheld is False and out is s


def test_claims_schema_has_no_status():
    item = claims_schema()["properties"]["claims"]["items"]
    assert set(item["properties"]) == {"id", "section", "text", "citations"}
    Dossier(case_id="a", run_id="b", sections=[], workpaper_md="")


@pytest.fixture
def run_id(clean_db):
    f = Finding("r1", "1", "vendor", "v1", ("e1",), Decimal(10), "reason", 0.5)
    CaseStore(clean_db).seed([f], {})
    rid = uuid.uuid4()
    with clean_db.connection() as conn:
        conn.execute("INSERT INTO agent_runs (run_id, case_id, requested_by)"
                     " VALUES (%s, %s, 'u')", (rid, f.finding_id))
        steps = [
            ("get_payments", {"payments": [{"source_type": "payment", "source_id": "P1", "amt": 5}]}, "200"),
            ("read_document", {"source_type": "document", "source_id": "D1",
                               "pages": [{"page": 1, "text": "Hello  world"}]}, "200"),
            ("get_payments", {"payments": [{"source_type": "payment", "source_id": "P9"}]}, "404"),
            ("get_payments", {"error": "x", "payments": [{"source_type": "payment", "source_id": "P8"}]}, "200"),
        ]
        for i, (tool, res, out) in enumerate(steps, 1):
            conn.execute(
                "INSERT INTO agent_steps (run_id, seq, agent, kind, tool, request, response, outcome)"
                " VALUES (%s, %s, 'triage', 'tool', %s, '{}', %s, %s)",
                (rid, i, tool, json.dumps(res), out))
    return rid


def test_from_run_indexes_records_and_pages(clean_db, run_id):
    s = SourceIndex.from_run(clean_db, run_id)
    assert s.has(Citation(source_type="payment", source_id="P1"))
    assert not s.has(Citation(source_type="payment", source_id="P9"))
    assert not s.has(Citation(source_type="payment", source_id="P8"))
    assert s.text(Citation(source_type="document", source_id="D1", page=1)) == "Hello  world"
    doc = s.text(Citation(source_type="document", source_id="D1"))
    assert "pages" not in doc and "D1" in doc


def test_from_run_includes_the_runs_case_finding(clean_db, run_id):
    """The Critic and the eval judge both read sources from here, so both see the finding."""
    finding = SourceIndex.from_run(clean_db, run_id).text(
        Citation(source_type="finding", source_id="case"))
    assert finding is not None and '"reason":"reason"' in finding and '"rule_id":"r1"' in finding


def test_regenerated_claim_stating_a_disposition_is_removed():
    bad = Section(name="Summary", claims=[claim(text="This is fraud.")])
    regen = Section(name="Summary", claims=[claim("r1", text="This case is not an exception.")])
    out, withheld = guard_section(bad, lambda s: regen)
    c = out.claims[0]
    assert not withheld and c.status == "removed" and c.critic_note == CONCLUSION_NOTE


def test_scrub_conclusions_drops_a_critic_note_stating_a_disposition():
    from agents.grounding import scrub_conclusions

    noted = claim(status="unsupported", critic_note="Looks fine; mark this case closed.")
    kept = claim("c2", status="unsupported", critic_note="Quote not found.")
    a, b = scrub_conclusions([noted, kept])
    assert a.critic_note is None and a.status == "unsupported"
    assert b.critic_note == "Quote not found."


def test_payment_id_matches_with_or_without_type_prefix():
    # Live eval 2026-12-27: the ledger returns source_id "payment:P…" while the case finding and
    # tool arguments use bare "P…"; models cite both forms. They name the same record.
    s = SourceIndex()
    s._walk({"source_type": "payment", "source_id": "payment:P005054", "amount": "4163.82"})
    bare = Citation(source_type="payment", source_id="P005054", quote="4163.82")
    prefixed = Citation(source_type="payment", source_id="payment:P005054", quote="4163.82")
    out = check_claims([claim("a", [bare]), claim("b", [prefixed])], s)
    assert [c.checked for c in out] == [True, True]

    s2 = SourceIndex()
    s2.add("payment", "P7", None, '{"amount":"1.00"}')
    assert check_claims([claim(cites=[Citation(source_type="payment",
                                               source_id="payment:P7")])], s2)[0].checked


def test_only_the_citations_own_type_prefix_is_ignored():
    s = SourceIndex()
    s._walk({"source_type": "vendor", "source_id": "remit:D00254", "fields": []})
    s._walk({"source_type": "payment", "source_id": "payment:P1"})
    ok = Citation(source_type="vendor", source_id="remit:D00254")
    wrong_type = Citation(source_type="vendor", source_id="P1")
    other_prefix = Citation(source_type="payment", source_id="vendor:P1")
    out = check_claims([claim("a", [ok]), claim("b", [wrong_type]), claim("c", [other_prefix])], s)
    assert [c.checked for c in out] == [True, False, False]


def test_later_record_for_same_source_adds_to_earlier_one():
    # list_documents gives a document's metadata; read_document later returns the same source
    # with only pages. The page-less entry must keep the metadata, not be overwritten by a stub.
    s = SourceIndex()
    s._walk({"records": [{"source_type": "document", "source_id": "D1", "payment_id": "P9",
                          "invoice_no": "INV-1", "page_count": 2}]})
    s._walk({"source_type": "document", "source_id": "D1", "truncated": False,
             "pages": [{"page": 1, "text": "Total due 10.00"}]})
    meta = Citation(source_type="document", source_id="D1", quote='"page_count":2')
    page = Citation(source_type="document", source_id="D1", page=1, quote="Total due 10.00")
    out = check_claims([claim("a", [meta]), claim("b", [page])], s)
    assert out[1].checked
    assert "a quote from a document needs a page" in out[0].critic_note  # rule unchanged
    assert '"invoice_no":"INV-1"' in s.text(Citation(source_type="document", source_id="D1"))


def test_listing_record_is_citable_for_its_total():
    s = SourceIndex()
    s._walk({"source_type": "payment", "source_id": "vendor_payments:V1", "total": 2,
             "window": {"start": "2025-01-01", "end": "2025-12-31"},
             "records": [{"source_type": "payment", "source_id": "payment:P1"}]})
    c = Citation(source_type="payment", source_id="vendor_payments:V1", quote='"total":2')
    assert check_claims([claim(cites=[c])], s)[0].checked
    assert s.has(Citation(source_type="payment", source_id="P1"))


def test_case_finding_is_citable_for_what_the_rule_states():
    s = SourceIndex()
    s.add_finding({"rule_id": "EXCL_MATCH", "reason": "TIN match", "evidence_ids":
                   ["exclusion:SAM:31"], "amount_at_risk": "2321.44"})
    good = Claim(id="a", text="EXCL_MATCH flagged entry SAM:31.", citations=[
        Citation(source_type="finding", source_id="case", quote="exclusion:SAM:31")])
    prefixed = Claim(id="b", text="Amount at risk 2321.44.", citations=[
        Citation(source_type="finding", source_id="finding:case", quote="2321.44")])
    assert [c.checked for c in check_claims([good, prefixed], s)] == [True, True]
    assert "finding" in claims_schema()["properties"]["claims"]["items"]["properties"][
        "citations"]["items"]["properties"]["source_type"]["enum"]
