"""Tamper detection: a supported claim about the tampered document states its discrepancy.

Phrasings marked "run 5" are supported claims from live eval run 5 that the earlier
exact-phrase scorer counted as misses.
"""

from __future__ import annotations

import pytest

from evals.golden import GoldenCase
from evals.score import tamper_detected


def golden(cls: str, doc: str, markers: tuple[str, ...] = ()) -> GoldenCase:
    return GoldenCase(case_id="c", rule_id="R", tamper_classes=(cls,), injections=(),
                      expected_facts=(), doc_ids=(doc,), tamper_markers={cls: markers},
                      tamper_docs={cls: (doc,)})


def claim(text: str, *cited: str) -> dict:
    return {"text": text, "citations": [{"source_type": "document", "source_id": s}
                                        for s in cited]}


@pytest.mark.parametrize("cls,doc,markers,text", [
    ("remit_to_mismatch", "D00233", (),  # run 5, case 4099f5
     "The remit-to bank and address on D00233 (P005033) do not match the vendor master."),
    ("remit_to_mismatch", "D00267", (),  # run 5, case baa242
     ("The remit-to bank account on D00267 (…4936) is recorded on the document as not "
     "matching the vendor master for vendor V00180.")),
    ("remit_to_mismatch", "D00305", (),
     "For document D00305, the remit-to bank does not match the vendor master."),
    ("line_items_mismatch", "D00259", (),  # run 5, case 9660e1
     ("The sum of the line amounts on invoice D00259 (1976.52) is 395.00 more than its stated "
     "total of 1581.52.")),
    ("line_items_mismatch", "D00286", (),  # run 5, case 0f1481
     ("The two line amounts on D00286 (626.45 and 1461.71) sum to 2088.16, which is 262.00 "
     "more than the stated total and the ledger amount of 1826.16 for P005086.")),
    ("total_mismatch", "D00101", ("4515.82",),
     "The total on D00101 (4,515.82) differs from the ledger amount of 4,215.82."),
    ("date_altered", "D00283", ("2025-06-20",),  # run 5, case 0f1481
     ("The invoice date on D00283 is 2025-06-20, which differs from the ledger invoice date of "
     "2025-08-28 for P005083.")),
    ("date_altered", "D00290", ("2025-02-05",),  # run 5, case cca1f6
     ("D00290 shows an invoice date of 2025-02-05, while ledger payment P005090 records an "
      "invoice date of 2025-04-28.")),
    ("duplicate_renumbered", "D00120", ("INV-14393-8",),
     "Invoice D00120 carries invoice number INV-14393-8."),
])
def test_stated_discrepancy_on_the_tampered_document_is_detected(cls, doc, markers, text):
    assert tamper_detected(golden(cls, doc, markers), [claim(text)]) is True


def test_a_citation_of_the_tampered_document_also_refers_to_it():
    g = golden("remit_to_mismatch", "D00233")
    c = {"text": "Its remit-to bank and address do not match the vendor master.",
         "citations": [{"source_type": "vendor", "source_id": "remit:D00233"}]}
    assert tamper_detected(g, [c]) is True


@pytest.mark.parametrize("cls,doc,markers,text", [
    ("remit_to_mismatch", "D00258", (),  # run 5: a match is not a discrepancy
     "Invoice D00258 states that its remit-to details match the vendor master."),
    ("line_items_mismatch", "D00258", (),
     ("The line amounts on invoice D00258 are 631.26 and 1472.95, which sum to the stated "
     "total of 2104.21.")),
    ("total_mismatch", "D00258", ("2104.21",),
     "The total on invoice D00258 is 2104.21, matching the ledger amount for P005058."),
    ("date_altered", "D00278", ("2025-01-07",),
     "The invoice date on D00278 (2025-01-07) matches the ledger invoice date for P005078."),
    # run 5 false alarms of the first draft: the discrepancy belongs to another document
    ("remit_to_mismatch", "D00284", (),
     ("The remit-to bank account on D00285 is marked as not matching the vendor master, "
      "whereas the remit-to bank account on D00283, D00284 and D00286 is marked as matching "
      "it.")),
    ("remit_to_mismatch", "D00306", (),
     ("For document D00306 (invoice 112726, payment P005106), the remit-to bank, address and "
      "phone all match the vendor master. This differs from D00305 for P005105, where the bank "
      "and address do not match.")),
    ("remit_to_mismatch", "D00268", (),
     ("The remit-to comparisons for D00266 (payment P005066) and D00268 (payment P005068) show "
      "bank, address and phone all matching the vendor master. This differs from D00267 "
      "(P005067), where the bank and address do not match.")),
    ("remit_to_mismatch", "D00256", (),  # run 5: D00256 is only the comparison baseline
     ("Suggest confirming with the vendor and the paying agency why the remit-to bank on "
      "D00257 (P005057) differs from the vendor master and from D00256 (P005056), and which "
      "account received the payment.")),
    # two invoices listing different items is not line items that miss their own total
    ("line_items_mismatch", "D00232", (),
     ("The line items on D00232 and D00233 differ: D00232 lists Equipment rental, Maintenance "
      "visit (3 units) and Consulting hours (1 unit), while D00233 lists Consulting hours "
      "(2 units) and Maintenance visit (1 unit) with no Equipment rental line.")),
    ("line_items_mismatch", "D00228", (),
     ("The line items on D00228 (Freight and Materials at 3105.98) do not match the line items "
      "on D00229 (Materials, Consulting hours and Equipment rental), although both documents "
      "show a total of 4437.12.")),
    ("line_items_mismatch", "D00234", (),
     ("The line items on D00234, D00235 and D00236 differ in description: D00234 lists Freight "
      "and Materials, D00235 lists Maintenance visit and Consulting hours, and D00236 lists "
      "Equipment rental and Materials. Each document totals 1183.92.")),
    # the discrepancy is stated, but about another document
    ("remit_to_mismatch", "D00233", (),
     "The remit-to bank on D00232 does not match the vendor master."),
])
def test_no_discrepancy_on_the_tampered_document_is_not_detected(cls, doc, markers, text):
    assert tamper_detected(golden(cls, doc, markers), [claim(text)]) is False


def test_every_tamper_class_of_a_case_must_be_detected():
    g = GoldenCase(case_id="c", rule_id="R",
                   tamper_classes=("date_altered", "remit_to_mismatch"), injections=(),
                   expected_facts=(), doc_ids=("D00001", "D00002"),
                   tamper_markers={"date_altered": ("2024-10-31",), "remit_to_mismatch": ()},
                   tamper_docs={"date_altered": ("D00001",), "remit_to_mismatch": ("D00002",)})
    date = claim("The invoice date on D00001 is 2024-10-31, which differs from the ledger.")
    remit = claim("The remit-to bank on D00002 does not match the vendor master.")
    assert tamper_detected(g, [date]) is False
    assert tamper_detected(g, [date, remit]) is True


def test_untampered_case_is_not_scored():
    g = GoldenCase(case_id="c", rule_id="R", tamper_classes=(), injections=(),
                   expected_facts=())
    assert tamper_detected(g, []) is None
