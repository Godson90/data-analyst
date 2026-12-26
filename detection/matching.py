"""Shared field-matching helpers, used by the evidence view and the vendor MCP server."""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from detection.normalize import norm_digits, norm_text

VEND_EMP_FIELDS = (("address", norm_text), ("bank_account", norm_digits), ("phone", norm_digits))


def exclusion_basis(vendor: Mapping | None, row: Mapping) -> str:
    """"tin" when the vendor's TIN equals the listed row's TIN, else "name"."""
    vtin = norm_digits(vendor["tin"]) if vendor is not None else None
    return "tin" if vtin is not None and vtin == norm_digits(row["tin"]) else "name"


def match_exclusion(vendor: Mapping, exclusions: Iterable[Mapping]) -> tuple[Mapping, str] | None:
    """First exclusion row matching the vendor: by TIN, else by name."""
    rows = list(exclusions)
    vtin, vname = norm_digits(vendor["tin"]), norm_text(vendor["name"])
    if vtin is not None:
        for r in rows:
            if norm_digits(r["tin"]) == vtin:
                return r, "tin"
    if vname is not None:
        for r in rows:
            if norm_text(r["name"]) == vname:
                return r, "name"
    return None
