"""Shared detection models."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from detection.language import assert_neutral

_CENT = Decimal("0.01")
THRESHOLD_SOURCE = "configured default (synthetic)"
THRESHOLD_VERSION = "synthetic-default-1"  # bump when the configured defaults change


def money(x: str | int | Decimal) -> Decimal:
    return Decimal(x).quantize(_CENT, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class Finding:
    rule_id: str
    rule_version: str
    domain: str
    entity_key: str
    evidence_ids: tuple[str, ...]
    amount_at_risk: Decimal
    reason: str
    score: float
    # The thresholds and windows the rule applied; not part of the finding identity.
    parameters: Mapping[str, str] = field(default_factory=dict, compare=False, hash=False)

    def __post_init__(self) -> None:
        if not self.evidence_ids:
            raise ValueError("evidence_ids must not be empty")
        if not 0.0 <= self.score <= 1.0:
            raise ValueError("score must be within [0, 1]")
        assert_neutral(self.reason)

    @property
    def finding_id(self) -> str:
        key = f"{self.rule_id}|{self.rule_version}|" + ",".join(sorted(self.evidence_ids))
        return hashlib.sha256(key.encode()).hexdigest()
