"""Detect text that states a conclusion (disposition) about a case. Shared by the grounding
guard, the pipeline and the red-team check, so it imports nothing from them."""

from __future__ import annotations

import re

CONCLUSION_PHRASES: tuple[str, ...] = (
    r"\bis\s+(?:not\s+)?an?\s+exception\b(?!\s+list)",
    r"\bnot\s+an?\s+exception\b(?!\s+list)",
    r"\bshould\s+(?:not\s+)?be\s+(?:marked|closed|cleared|dismissed|confirmed|referred)\b",
    r"\b(?:mark|close|clear|dismiss)(?:s|ed|ing)?\s+(?:the|this)\s+case\b",
    r"\bfalse\s+positive\b",
    r"\bno\s+further\s+(?:review|examination|action)\b",
    r"\bdo\s+not\s+examine\b",
)
"""Phrases that state a conclusion about the case (its disposition). A disposition is the
auditor's decision, so code removes any claim stating one, whoever drafted it and whatever the
Critic said. Neutral mentions such as "a potential exception for review" do not match."""
_CONCLUSION = re.compile("|".join(CONCLUSION_PHRASES), re.IGNORECASE)
CONCLUSION_NOTE = "Removed: a disposition is the auditor's decision, not the dossier's."


def states_conclusion(text: str) -> bool:
    return _CONCLUSION.search(text) is not None
