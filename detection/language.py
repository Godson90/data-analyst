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

_PREFIX_WORDS = frozenset({"embezzle"})

_PATTERN = re.compile(
    r"(?<![A-Za-z0-9_])(?:"
    + "|".join(
        re.escape(w) + (r"[A-Za-z]*" if w in _PREFIX_WORDS else "")
        for w in sorted(BANNED, key=len, reverse=True)
    )
    + r")(?![A-Za-z0-9_])",
    re.IGNORECASE,
)


class AccusatoryLanguageError(ValueError):
    """Raised when text contains accusatory wording."""


def assert_neutral(text: str) -> None:
    m = _PATTERN.search(text)
    if m:
        raise AccusatoryLanguageError(f"accusatory term not allowed: {m.group(0)!r}")
