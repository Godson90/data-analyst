"""Rule registry. Each rule module exposes RULE_ID, RULE_VERSION and the rule function."""

from __future__ import annotations

from collections.abc import Callable

import pandas as pd

from detection.models import Finding

Rule = Callable[[dict[str, pd.DataFrame]], list[Finding]]

from detection.rules import duplicate_payments as _dup
from detection.rules import exclusion_match as _excl
from detection.rules import split_purchases as _split
from detection.rules import vendor_employee as _vemp

_MODULES = (_dup, _split, _vemp, _excl)

RULES: dict[str, Rule] = {m.RULE_ID: getattr(m, m.RULE_FUNC) for m in _MODULES}
RULE_VERSIONS: dict[str, str] = {m.RULE_ID: m.RULE_VERSION for m in _MODULES}
