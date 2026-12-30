"""Process settings read from the environment, shared by every process that needs them."""

from __future__ import annotations

import os


class SettingMissing(RuntimeError):
    """A required setting is unset or invalid."""


def audit_verify_seconds() -> float:
    """Seconds between full audit-chain scans (``AUDIT_FULL_VERIFY_SECONDS``).

    The worker that scans and every process that reports verification status must agree on
    it, so there is no default: unset, empty, non-numeric or non-positive raises.
    """
    name = "AUDIT_FULL_VERIFY_SECONDS"
    raw = (os.environ.get(name) or "").strip()
    try:
        seconds = float(raw)
    except ValueError:
        seconds = 0.0
    if not seconds > 0 or seconds == float("inf"):
        raise SettingMissing(f"{name} is not set")
    return seconds
