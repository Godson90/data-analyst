"""Model roles are configuration: defaults here, environment overrides per role."""

from __future__ import annotations

import os
from dataclasses import dataclass, replace

MAX_TOKENS = 16000


@dataclass(frozen=True)
class AgentConfig:
    role: str
    model: str
    effort: str
    max_tokens: int = MAX_TOKENS


ROLE_DEFAULTS: dict[str, AgentConfig] = {
    c.role: c
    for c in (
        AgentConfig("triage", "claude-sonnet-5-5", "low"),
        AgentConfig("invoice_document", "claude-haiku-5-5", "medium"),
        AgentConfig("vendor", "claude-sonnet-5-5", "medium"),
        AgentConfig("critic", "claude-opus-5-5", "high"),
        AgentConfig("workpaper", "claude-sonnet-5-5", "medium"),
        AgentConfig("judge", "claude-opus-5-5", "high"),
    )
}


def agent_config(role: str) -> AgentConfig:
    """Defaults for ``role`` with ``AGENT_MODEL_<ROLE>`` / ``AGENT_EFFORT_<ROLE>`` applied."""
    base = ROLE_DEFAULTS[role]
    suffix = role.upper()
    return replace(
        base,
        model=os.environ.get(f"AGENT_MODEL_{suffix}") or base.model,
        effort=os.environ.get(f"AGENT_EFFORT_{suffix}") or base.effort,
    )


def deployment_name(model: str, role: str) -> str:
    """Foundry deployment for a role (``FOUNDRY_DEPLOYMENT_<ROLE>``), else the model id."""
    return os.environ.get(f"FOUNDRY_DEPLOYMENT_{role.upper()}") or model
