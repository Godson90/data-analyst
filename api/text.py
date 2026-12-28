"""Strict validation for auditor-entered free text (reasons, notes, workpaper text).

The text is stored exactly as entered; this only decides whether it is acceptable.
Messages are deliberately generic: they never echo the offending text.
"""

import re

# NUL and the C0 / C1 controls except \n and \t; bidi controls; zero-width characters.
_FORBIDDEN = re.compile(
    "[\x00-\x08\x0b-\x1f\x7f-\x9f"
    "\u202a-\u202e\u2066-\u2069"
    "\u200b-\u200d\u2060\ufeff]"
)


def validate_reason(value: str, *, max_len: int = 2000) -> str:
    """Return `value` unchanged if acceptable, else raise ValueError (generic message)."""
    if len(value) > max_len:
        raise ValueError("text is too long")
    if _FORBIDDEN.search(value):
        raise ValueError("text contains characters that are not allowed")
    if not value.strip():
        raise ValueError("text is required")
    return value
