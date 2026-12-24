"""Neutral-language guard: findings must never make accusatory statements."""

from __future__ import annotations

import re

BANNED: frozenset[str] = frozenset(
    {
        "fraud",
        "fraudulent",
        "fraudster",
        "embezzle",  # matches as a prefix: embezzled, embezzlement, ...
        "kickback",
        "kickbacks",
        "bribe",
        "bribery",
        "theft",
        "steal",
        "stole",
        "stolen",
        "criminal",
        "crime",
        "guilty",
        "scam",
        "misappropriate",
        "misappropriated",
        "misappropriation",
        "laundering",
        "illegal",
    }
)

# Whole-word patterns (with inflections). A bare stem such as "fraud" only matches as a
# complete word, so "defrauded" and "FRAUDX9" are not flagged; inflections are explicit.
_PATTERNS = (
    r"fraud(?:s|ulen[a-z]*|ster[a-z]*)?",
    r"embezzl[a-z]*",
    r"kickbacks?",
    r"brib(?:e|es|ed|ing|ery|eries)",
    r"thefts?",
    r"steal(?:s|ing)?|stole|stolen",
    r"crim(?:e|es|inals?|inally)",
    r"guilty",
    r"scam(?:s|med|ming|mer|mers)?",
    r"misappropriat[a-z]*",
    r"launder(?:s|ed|ing)?",
    r"illegal(?:ly)?",
)

_PATTERN = re.compile(
    r"(?<![A-Za-z0-9_])(?:" + "|".join(_PATTERNS) + r")(?![A-Za-z0-9_])",
    re.IGNORECASE,
)


class AccusatoryLanguageError(ValueError):
    """Raised when text contains accusatory wording."""


def assert_neutral(text: str) -> None:
    m = _PATTERN.search(text)
    if m:
        raise AccusatoryLanguageError(f"accusatory term not allowed: {m.group(0)!r}")
