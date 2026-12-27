from agents.agent_loop import system_prompt


def test_triage_prompt_requires_suggested_procedures_to_cite_what_they_name():
    # Live eval run 4: all three judge rejections were triage "suggested procedure"
    # claims naming documents or the rule's match without citing the record naming them.
    text = system_prompt("triage")
    assert "A suggested procedure is a claim like any other" in text
    assert "To suggest examining a document, cite that document's record." in text
    assert "cite the case finding" in text


def test_drafting_prompts_name_the_document_listing_and_the_id_and_amount_check():
    for role in ("triage", "invoice_document", "vendor"):
        text = system_prompt(role)
        assert 'source_id "documents:<payment id>"' in text
        assert "Every id and every amount a claim names must appear in a record it cites" in text
