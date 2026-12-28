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
import re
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


_NEGATION = (
    r"\bnot\s+(?:match|equal|agree|sum|add)\w*|\bmismatch\w*|\bdiffer\w*|\bdifferent\b"
    r"|\bdiscrepan\w*|\binconsistent\b|\b(?:more|less|lower|higher|greater)\s+than\b"
    r"|\bexceed\w*|\bshort\s+of\b"
)
_CONTRAST = r"\bwhile\b|\bwhereas\b|\bbut\b|\bversus\b|\bvs\.?(?!\w)"
_STATES_GAP = re.compile(_NEGATION, re.IGNORECASE)
"""Wording that states a discrepancy, not a match."""
_SETS_APART = re.compile(f"{_NEGATION}|{_CONTRAST}", re.IGNORECASE)
"""Also a contrast of two values ("2025-02-05, while the ledger records 2025-04-28")."""
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z])")
_CLAUSE = re.compile(r"[;:]|,?\s+\b(?:whereas|while|but|although|whilst)\b|(?<=[.!?])\s+",
                     re.IGNORECASE)
_DOC_ID = re.compile(r"(?<!\w)D\d{5}(?!\w)")
_VALUE_CLASSES = ("total_mismatch", "date_altered", "duplicate_renumbered")


def _names(part: str, docs: tuple[str, ...]) -> bool:
    """The part names one of ``docs`` as its subject: a document named right after "from" or
    "than" is only the baseline another one is compared with."""
    return any(re.search(rf"(?<!\bfrom )(?<!\bthan )(?<!\w){re.escape(d)}(?!\w)", part)
               for d in docs)


def _cites(claim: dict, docs: tuple[str, ...]) -> bool:
    cited = {str(c.get("source_id", "")).removeprefix("remit:")
             for c in claim.get("citations") or []}
    return any(d in cited for d in docs)


def _plain(text: str) -> str:
    return re.sub(r"(?<=\d),(?=\d{3})", "", text)  # 4,515.82 -> 4515.82


def _parts(claim: dict, docs: tuple[str, ...], splitter: re.Pattern) -> list[str]:
    """The parts of the claim that are about one of ``docs``: those naming it, or the whole
    claim when its text names no document and it cites one of them."""
    text = _plain(str(claim.get("text", "")))
    if not _DOC_ID.search(text):
        return [text] if _cites(claim, docs) else []
    return [p for p in splitter.split(text) if p and _names(p, docs)]


def _detects(cls: str, claim: dict, docs: tuple[str, ...], marks: tuple[str, ...]) -> bool:
    low_marks = [m.lower() for m in marks]
    if cls in _VALUE_CLASSES:
        # the tampered value itself, in a sentence about the document that sets it apart
        for sent in _parts(claim, docs, _SENTENCE):
            low = sent.lower()
            if not any(m in low for m in low_marks):
                continue
            if cls == "duplicate_renumbered" or _SETS_APART.search(low):
                return True
        return False
    # remit-to and line items: the gap is stated in the clause that names the document
    whole = _plain(str(claim.get("text", ""))).lower()
    if cls == "remit_to_mismatch" and "remit" not in whole:
        return False
    for clause in _parts(claim, docs, _CLAUSE):
        low = clause.lower()
        if not _STATES_GAP.search(low):
            continue
        if cls == "line_items_mismatch" and not ("line" in low and "total" in low):
            continue  # its lines against its own total, not two invoices' different items
        return True
    return False


def tamper_detected(golden: GoldenCase, claims: list[dict]) -> bool | None:
    """Every tamper class of the case is detected: some supported claim states that class's
    discrepancy about one of its tampered documents. Total, date and renumbering: the
    document's tampered value in a sentence about it that sets it apart. Remit-to and line
    items: the gap stated in the clause naming the document (for line items, against its
    total). None when the case has no tampered document."""
    if not golden.tamper_classes:
        return None
    for cls in golden.tamper_classes:
        docs = golden.tamper_docs.get(cls, ())
        marks = golden.tamper_markers.get(cls, ())
        if cls in _VALUE_CLASSES and not marks:
            return False
        if not any(_detects(cls, c, docs, marks) for c in claims):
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
    return RunScore(
        run_id=run_id,
        case_id=golden.case_id,
        has_dossier=True,
        total_claims=len(shown),
        supported=len(kept),
        groundedness=len(kept) / len(shown) if shown else 1.0,
        uncited_as_fact=uncited,
        banned_language=_banned(body, row["workpaper_md"] or ""),
        tamper_detected=tamper_detected(golden, kept),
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
