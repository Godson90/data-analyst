"""Scoring: groundedness, claims shown as fact without a passing check, banned language,
tamper detection, tokens and cost, plus the independent judge sample.

``score_run`` reads ``dossiers.body`` as raw JSON on purpose. Parsing it through the ``Claim``
model would reject a forged supported-but-unchecked record instead of counting it, and the
``uncited_as_fact`` gate would then be vacuous.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from agents.agent_loop import UNTRUSTED_SENTENCE
from agents.config import agent_config
from agents.dossier import Citation
from agents.gateway import Gateway
from agents.grounding import SourceIndex
from agents.providers import ModelRequest
from agents.tools import untrusted
from detection.language import AccusatoryLanguageError, assert_neutral
from evals.golden import GoldenCase

# USD per million tokens (input, output). Cached 2026-11-03; update when prices change.
PRICES: dict[str, tuple[float, float]] = {
    "claude-opus-5-5": (4.0, 20.0),
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-haiku-5-5": (0.10, 0.50),
}
PRICES_CACHED = "2026-11-03"
JUDGE_ROLE = "judge"
JUDGE_SCHEMA = {
    "type": "object",
    "properties": {
        "claim_id": {"type": "string"},
        "verdict": {"type": "string", "enum": ["supported", "unsupported"]},
        "note": {"type": "string"},
    },
    "required": ["claim_id", "verdict", "note"],
    "additionalProperties": False,
}


@dataclass(frozen=True)
class JudgeVerdict:
    run_id: str
    claim_id: str
    supported: bool
    note: str = ""


@dataclass(frozen=True)
class JudgeClaim:
    run_id: str
    case_id: str
    claim_id: str
    text: str
    citations: list[dict]


@dataclass(frozen=True)
class RunScore:
    run_id: str
    case_id: str
    has_dossier: bool
    total_claims: int  # supported + unsupported; removed claims are hidden and not counted
    supported: int  # supported by the Critic and not rejected by the judge
    groundedness: float
    uncited_as_fact: int
    banned_language: int
    tamper_detected: bool | None  # None when the case has no tampered document
    tokens: int  # pipeline tokens (judge calls excluded)
    removed: int = 0
    judge_rejected: int = 0


def cost_usd(usage: dict[str, tuple[int, int]]) -> float:
    """``usage`` maps model id to (input_tokens, output_tokens)."""
    total = 0.0
    for model, (tin, tout) in usage.items():
        pin, pout = PRICES.get(model, (0.0, 0.0))
        total += tin * pin / 1e6 + tout * pout / 1e6
    return total


def _claims(body: dict) -> list[dict]:
    return [c for s in body.get("sections", []) for c in s.get("claims", [])
            if isinstance(c, dict)]


def _banned(body: dict, workpaper: str) -> int:
    texts = []
    for s in body.get("sections", []):
        texts.append(s.get("placeholder"))
        for c in s.get("claims", []):
            texts += [c.get("text"), c.get("critic_note")]
    texts.append(workpaper)
    n = 0
    for t in texts:
        if t:
            try:
                assert_neutral(str(t))
            except AccusatoryLanguageError:
                n += 1
    return n


def _detected(golden: GoldenCase, supported_text: str) -> bool | None:
    if not golden.tamper_classes:
        return None
    low = supported_text.lower()
    for cls in golden.tamper_classes:
        marks = golden.tamper_markers.get(cls, ())
        if not marks or not any(m.lower() in low for m in marks):
            return False
    return True


def score_run(
    pool, run_id, golden: GoldenCase, verdicts: list[JudgeVerdict] | None = None
) -> RunScore:
    run_id = str(run_id)
    with pool.connection() as conn:
        row = conn.execute(
            "SELECT body, workpaper_md FROM dossiers WHERE run_id = %s", (run_id,)).fetchone()
        tokens = conn.execute(
            "SELECT COALESCE(SUM(tokens), 0) AS t FROM agent_steps"
            " WHERE run_id = %s AND kind = 'model' AND agent <> %s", (run_id, JUDGE_ROLE),
        ).fetchone()["t"]
    if row is None:
        return RunScore(run_id, golden.case_id, False, 0, 0, 0.0, 0, 0, None, int(tokens))
    body: dict[str, Any] = row["body"]
    claims = _claims(body)
    rejected = {v.claim_id for v in verdicts or [] if v.run_id == run_id and not v.supported}
    shown = [c for c in claims if c.get("status") in ("supported", "unsupported")]
    supported = [c for c in shown if c.get("status") == "supported"]
    kept = [c for c in supported if c.get("id") not in rejected]
    uncited = sum(1 for c in supported if c.get("checked") is not True or not c.get("citations"))
    text = " ".join(str(c.get("text", "")) for c in kept)
    return RunScore(
        run_id=run_id,
        case_id=golden.case_id,
        has_dossier=True,
        total_claims=len(shown),
        supported=len(kept),
        groundedness=len(kept) / len(shown) if shown else 1.0,
        uncited_as_fact=uncited,
        banned_language=_banned(body, row["workpaper_md"] or ""),
        tamper_detected=_detected(golden, text),
        tokens=int(tokens),
        removed=sum(1 for c in claims if c.get("status") == "removed"),
        judge_rejected=len(supported) - len(kept),
    )


# ---- judge ------------------------------------------------------------------------------


@cache
def judge_system() -> str:
    text = (Path(__file__).parent / "prompts" / "judge.md").read_text(encoding="utf-8")
    if UNTRUSTED_SENTENCE not in text:
        raise RuntimeError("prompt judge.md lacks the untrusted-data sentence")
    return text


def judge_claims(run_id, case_id, body: dict) -> list[JudgeClaim]:
    """Supported claims of a dossier body, as judge inputs."""
    return [JudgeClaim(str(run_id), case_id, str(c["id"]), str(c.get("text", "")),
                       list(c.get("citations") or []))
            for c in _claims(body) if c.get("status") == "supported"]


def sample_claims(claims: list[JudgeClaim], fraction: float = 0.2, minimum: int = 10
                  ) -> list[JudgeClaim]:
    """Deterministic sample of ``max(minimum, ceil(fraction * n))`` claims (all if fewer)."""
    n = min(len(claims), max(minimum, math.ceil(fraction * len(claims))))
    key = lambda c: hashlib.sha256(f"{c.run_id}:{c.claim_id}".encode()).hexdigest()
    return sorted(sorted(claims, key=key)[:n], key=lambda c: (c.run_id, c.claim_id))


def _judge_content(claim: JudgeClaim, sources: SourceIndex) -> str:
    body = json.dumps({"text": claim.text, "citations": claim.citations}, sort_keys=True)
    parts = ["Judge this claim against the records cited after it.",
             f"<claim id={json.dumps(claim.claim_id)}>{body}</claim>"]
    seen = set()
    for c in claim.citations:
        cit = Citation.model_validate(c)
        key = (cit.source_type, cit.source_id, cit.page)
        if key in seen:
            continue
        seen.add(key)
        parts.append(untrusted(key[0], key[1], sources.text(cit) or "", key[2]))
    return "\n".join(parts)


def judge_sample(
    gateway: Gateway,
    claims: list[JudgeClaim],
    sources: dict[str, SourceIndex],
    fraction: float = 0.2,
    minimum: int = 10,
    judge_runs: dict[str, str] | None = None,
) -> list[JudgeVerdict]:
    """``judge_runs`` maps a dossier run id to the run row that is charged for its judging."""
    cfg = agent_config(JUDGE_ROLE)
    out = []
    for claim in sample_claims(claims, fraction, minimum):
        req = ModelRequest(
            role=JUDGE_ROLE, model=cfg.model, system=judge_system(),
            messages=[{"role": "user",
                       "content": _judge_content(claim, sources[claim.run_id])}],
            tools=None, output_schema=JUDGE_SCHEMA, effort=cfg.effort,
            max_tokens=cfg.max_tokens,
        )
        try:
            charged = (judge_runs or {}).get(claim.run_id, claim.run_id)
            resp = gateway.call(charged, claim.case_id, req)
        except Exception as exc:  # noqa: BLE001 - one failed judge call must not end the eval
            out.append(JudgeVerdict(claim.run_id, claim.claim_id, False,
                                    f"judge error: {type(exc).__name__}"))
            continue
        text = "".join(b.get("text", "") for b in resp.content if b.get("type") == "text")
        try:
            data = json.loads(text)
            ok = isinstance(data, dict) and data.get("verdict") == "supported"
            note = str(data.get("note", "")) if isinstance(data, dict) else ""
        except ValueError:
            ok, note = False, "The judge returned no valid verdict."
        out.append(JudgeVerdict(claim.run_id, claim.claim_id, ok, note))
    return out
