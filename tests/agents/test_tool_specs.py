from agents.tools import definitions


def _tool(role: str, name: str) -> dict:
    return next(t for t in definitions(role) if t["name"] == name)


def test_vendor_agent_can_list_the_case_documents():
    # Live eval 2026-12-27: without list_documents the vendor agent guessed doc ids and called
    # compare_remit_to with payment ids, which the scope guard refused (red-team 404s).
    names = {t["name"] for t in definitions("vendor")}
    assert {"list_documents", "compare_remit_to"} <= names


def test_doc_id_arguments_say_what_a_document_id_is():
    for role, name in (("vendor", "compare_remit_to"), ("invoice_document", "read_document")):
        desc = _tool(role, name)["input_schema"]["properties"]["doc_id"].get("description", "")
        assert "list_documents" in desc and "D" in desc and "payment" in desc.lower()
