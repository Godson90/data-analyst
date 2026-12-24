"""Normalizers used to compare identifiers across source systems."""

from __future__ import annotations

import re

_ABBREV = {"st": "street", "ave": "avenue", "ste": "suite"}


def norm_invoice(s: str | None) -> str | None:
    if s is None:
        return None
    t = re.sub(r"[^A-Z0-9]", "", str(s).upper())
    t = t.removeprefix("INV")
    t = t.lstrip("0")
    return t or None


def norm_text(s: str | None) -> str | None:
    if s is None:
        return None
    t = re.sub(r"[^\w\s]", " ", str(s).casefold())
    words = [_ABBREV.get(w, w) for w in t.split()]
    return " ".join(words) or None


def norm_digits(s: str | None) -> str | None:
    if s is None:
        return None
    t = re.sub(r"\D", "", str(s))
    return t or None
