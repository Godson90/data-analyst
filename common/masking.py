"""Masking shared by the vendor tool and the case export: last-4 only, never the full number."""

from __future__ import annotations

import re
from typing import Any

from db.documents import _last4
from detection.normalize import norm_digits

_LONG_DIGITS = re.compile(r"(?<![0-9A-Za-z])\d{9,}(?![0-9A-Za-z])")
# A formatted number: digits split by spaces or dashes with 9+ digits in all.
_SPACED_DIGITS = re.compile(r"(?<![0-9A-Za-z])\d(?:[ -]?\d){8,}(?![0-9A-Za-z])")
_SENSITIVE_KEY = re.compile(r"bank|routing|phone|account", re.IGNORECASE)


def mask(value: str | None) -> str | None:
    """Last-4 form of a number (``…1234``); None when it has no digits."""
    return None if norm_digits(value) is None else _last4(value)


def scrub_text(text: str) -> str:
    """Replace any run of 9+ digits (possibly space or dash separated) with its last-4 form.

    Hex hashes are left alone: a digit run inside one touches a letter, so it never matches."""
    text = _LONG_DIGITS.sub(lambda m: _last4(m.group()), text)
    return _SPACED_DIGITS.sub(lambda m: _last4(m.group()), text)


def scrub(value: Any) -> Any:
    """Deep-copy ``value`` masking account, routing and phone fields by key and scrubbing
    long digit runs from every string."""
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if isinstance(k, str) and _SENSITIVE_KEY.search(k) and isinstance(v, (str, int)) \
                    and not isinstance(v, bool):
                out[k] = mask(str(v))
            else:
                out[k] = scrub(v)
        return out
    if isinstance(value, (list, tuple)):
        return [scrub(v) for v in value]
    if isinstance(value, str):
        return scrub_text(value)
    return value
