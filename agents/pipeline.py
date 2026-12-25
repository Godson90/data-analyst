"""LangGraph dossier pipeline: triage -> (invoice_document || vendor) -> critic -> workpaper.

Agents only read (case-scoped, read-only tools) and draft claims. Code assigns claim ids,
checks every citation, applies the Critic's verdicts, removes conclusions about the case,
guards the language and renders the workpaper from supported claims only.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TypedDict

from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.graph import END, START, StateGraph
from psycopg.types.json import Jsonb
from pydantic import ValidationError

from agents.agent_loop import AgentLoopLimit, run_agent
from agents.dossier import SECTION_NAMES, Citation, Claim, Dossier, Section, claims_schema
from agents.gateway import BudgetExceeded, DailyCapReached, Gateway, ModelRefusal
from agents.grounding import SourceIndex, apply_verdicts, check_claims, guard_section
from agents.providers import ReplayMiss
from agents.queue import Job
from agents.tools import ToolClient, untrusted
from api.audit import AuditLog, canonical_json
from api.cases import CaseStore
from db.tx import bound
from detection.language import AccusatoryLanguageError, assert_neutral
from detection.models import Finding
from mcp_servers.scope import load_scope

log = logging.getLogger(__name__)

WORKER_ACTOR = "system:dossier-worker"
MAX_ATTEMPTS = 3
BANNER = "AI-drafted from the records below. Verify before relying on it."
TERMINAL: tuple[tuple[type[Exception], str], ...] = (
    (BudgetExceeded, "budget exceeded"),
    (DailyCapReached, "daily cap reached"),
    (ModelRefusal, "model declined the request"),
    (ReplayMiss, "recording missing"),
    (AgentLoopLimit, "agent did not finish"),
)
RETRIES_EXHAUSTED = "run failed after retries"
WORKER_GONE = "worker stopped responding"

ROLE_SECTIONS: dict[str, tuple[str, ...]] = {
    "triage": ("Summary", "Payments", "Open questions / suggested procedures"),
    "invoice_document": ("Invoice examination",),
    "vendor": ("Vendor profile",),
}
SECTION_ROLE = {s: role for role, secs in ROLE_SECTIONS.items() for s in secs}

# Agents never decide whether a case is an exception (global constraint); code removes it.
_CONCLUSION = re.compile(
    r"\b(?:not\s+an?\s+exception|is\s+an?\s+exception|no\s+exception|false\s+positive"
    r"|(?:mark|close|clear|dismiss)(?:s|ed|ing)?\s+(?:the|this)\s+case"
    r"|no\s+further\s+(?:review|examination|action)|do\s+not\s+examine)\b",
    re.IGNORECASE,
)
CONCLUSION_NOTE = "Removed: agents do not decide whether a case is an exception."


def triage_schema() -> dict:
    schema = claims_schema()
    schema["properties"]["examine_documents"] = {"type": "boolean"}
    schema["required"] = [*schema["required"], "examine_documents"]
    return schema


def _object(props: dict) -> dict:
    return {"type": "object", "properties": props, "required": list(props),
            "additionalProperties": False}


_S = {"type": "string"}
_STATUS = {"type": "string", "enum": ["supported", "unsupported", "removed"]}
VERDICTS_SCHEMA = _object({"verdicts": {"type": "array", "items": _object(
    {"claim_id": _S, "status": _STATUS, "note": _S})}})
OUTLINE_SCHEMA = _object({"sections": {"type": "array", "items": _object(
    {"heading": _S, "claim_ids": {"type": "array", "items": _S}})}})


class RunState(TypedDict, total=False):
    run_id: str
    case_id: str
    finding: dict
    examine_documents: bool
    has_documents: bool
    triage_claims: list[dict]
    invoice_claims: list[dict]
    vendor_claims: list[dict]
    claims: list[dict]
    dossier: dict


@dataclass
class PipelineDeps:
    pool: Any
    gateway: Gateway
    audit: AuditLog
    tools_for: Callable[[str, str], ToolClient]
    checkpointer: PostgresSaver


def make_checkpointer(conn) -> PostgresSaver:
    """``conn`` must be a dedicated psycopg connection with ``autocommit=True``,
    ``prepare_threshold=0`` and ``row_factory=dict_row`` (langgraph-checkpoint-postgres)."""
    saver = PostgresSaver(conn)
    saver.setup()
    return saver


def run_input(f: Finding) -> dict:
    """The only case data sent to a model: the finding. Never notes."""
    return {
        "rule_id": f.rule_id,
        "reason": f.reason,
        "evidence_ids": list(f.evidence_ids),
        "amount_at_risk": str(f.amount_at_risk),
    }


def _json(obj: Any) -> str:
    return canonical_json(obj).decode("utf-8")


def _finding_block(finding: dict) -> str:
    return f"<case_finding>\n{_json(finding)}\n</case_finding>"


def _drafts(role: str, data: dict, *, prefix: str = "", section: str | None = None) -> list[dict]:
    """Claims as drafted, with ids assigned in code and sections limited to the role's own."""
    allowed = ROLE_SECTIONS[role]
    out = []
    for i, raw in enumerate(data.get("claims") or [], start=1):
        if not isinstance(raw, dict):
            continue
        cits = []
        for c in raw.get("citations") or []:
            try:
                cits.append(Citation.model_validate(c).model_dump(mode="json"))
            except ValidationError:
                continue
        sec = section or (raw.get("section") if raw.get("section") in allowed else allowed[0])
        out.append(
            {"id": f"{role}-{prefix}{i}", "section": sec, "text": str(raw.get("text") or ""),
             "citations": cits}
        )
    return out


def _claim(d: dict) -> Claim:
    return Claim.model_validate({k: v for k, v in d.items() if k != "section"})


def _neutral(text: str) -> bool:
    try:
        assert_neutral(text)
    except AccusatoryLanguageError:
        return False
    return True


def _set_step(pool, run_id: str, step: str) -> None:
    with pool.connection() as conn:
        conn.execute(
            "UPDATE agent_runs SET current_step = %s, updated_at = now() WHERE run_id = %s",
            (step, run_id),
        )


def _critic_content(claims: list[Claim], sources: SourceIndex) -> str:
    parts = ["Review each claim against the records cited after it."]
    for c in claims:
        body = {"text": c.text, "citations": [x.model_dump(mode="json") for x in c.citations]}
        parts.append(f"<claim id={json.dumps(c.id)}>{_json(body)}</claim>")
        seen = set()
        for cit in c.citations:
            key = (cit.source_type, cit.source_id, cit.page)
            if key not in seen:
                seen.add(key)
                parts.append(untrusted(*key[:2], sources.text(cit) or "", cit.page))
    return "\n".join(parts)


def _refs(c: Claim) -> str:
    return "; ".join(
        f"{x.source_type} {x.source_id}" + (f" p. {x.page}" if x.page is not None else "")
        for x in c.citations
    )


def _line(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def render_workpaper(case_id: str, run_id: str, outline: list, supported: list) -> str:
    """Markdown from supported claims' text and citations only; headings must be neutral."""
    by_id = {c.id: (section, c) for section, c in supported}
    lines = ["# Workpaper draft", "", f"Case {case_id} · Run {run_id}", "", BANNER, ""]
    used: set[str] = set()

    def emit(heading: str, ids: list[str]) -> None:
        lines.extend([f"## {heading}", ""])
        for i in ids:
            used.add(i)
            c = by_id[i][1]
            lines.append(f"- {_line(c.text)} (Sources: {_refs(c)})")
        lines.append("")

    for sec in outline:
        if not isinstance(sec, dict):
            continue
        ids = []
        for i in sec.get("claim_ids") or []:
            if i in by_id and i not in used and i not in ids:
                ids.append(i)
        if not ids:
            continue
        heading = _line(str(sec.get("heading") or ""))
        if not (0 < len(heading) <= 120 and _neutral(heading)):
            heading = by_id[ids[0]][0]
        emit(heading.lstrip("#").strip() or by_id[ids[0]][0], ids)
    for name in SECTION_NAMES:  # supported claims the outline left out are still shown
        rest = [c.id for s, c in supported if s == name and c.id not in used]
        if rest:
            emit(name, rest)
    if not supported:
        lines.extend(["No claim was supported by the records.", ""])
    return "\n".join(lines)


def build_graph(deps: PipelineDeps, checkpointer):
    pool, gateway = deps.pool, deps.gateway

    def drafting(role: str, key: str, content: Callable[[RunState], str], schema=None):
        def node(state: RunState) -> dict:
            run_id, case_id = state["run_id"], state["case_id"]
            _set_step(pool, run_id, role)
            tools = deps.tools_for(case_id, run_id)
            data = run_agent(
                gateway, tools, run_id, case_id, role, content(state),
                output_schema=schema or claims_schema(),
            )
            out: dict = {key: _drafts(role, data)}
            if role == "triage":
                out["examine_documents"] = data.get("examine_documents") is True
                out["has_documents"] = bool(load_scope(pool, case_id).doc_ids)
            return out

        return node

    def downstream(state: RunState) -> str:
        triage = [{k: c[k] for k in ("id", "section", "text", "citations")}
                  for c in state.get("triage_claims", [])]
        return (f"{_finding_block(state['finding'])}\n"
                f"<triage_claims>\n{_json(triage)}\n</triage_claims>")

    def route(state: RunState) -> list[str]:
        if state.get("examine_documents") and state.get("has_documents"):
            return ["invoice_document", "vendor"]
        return ["vendor"]

    def critic(state: RunState) -> dict:
        run_id, case_id = state["run_id"], state["case_id"]
        _set_step(pool, run_id, "critic")
        drafts = [*state.get("triage_claims", []), *state.get("invoice_claims", []),
                  *state.get("vendor_claims", [])]
        section = {d["id"]: d["section"] for d in drafts}
        sources = SourceIndex.from_run(pool, run_id)
        checked = check_claims([_claim(d) for d in drafts], sources)
        review = [c for c in checked if c.checked]
        verdicts: dict[str, tuple[str, str | None]] = {}
        if review:
            data = run_agent(gateway, None, run_id, case_id, "critic",
                             _critic_content(review, sources), output_schema=VERDICTS_SCHEMA)
            ids = {c.id for c in review}
            for v in data.get("verdicts") or []:
                if (isinstance(v, dict) and v.get("claim_id") in ids
                        and v.get("status") in ("supported", "unsupported", "removed")):
                    verdicts[v["claim_id"]] = (v["status"], str(v.get("note") or "") or None)
        final = []
        for c in apply_verdicts(checked, verdicts):
            if _CONCLUSION.search(c.text):
                c = c.model_copy(update={"status": "removed", "critic_note": CONCLUSION_NOTE})
            final.append({"section": section[c.id], **c.model_dump(mode="json")})
        return {"claims": final}

    def regenerate(run_id: str, case_id: str, sec: Section) -> Section:
        role = SECTION_ROLE[sec.name]
        claims = [{"section": sec.name, "text": c.text,
                   "citations": [x.model_dump(mode="json") for x in c.citations]}
                  for c in sec.claims]
        content = (
            "Restate these claims in neutral, factual language. Keep each claim's meaning and "
            f"citations.\n<restate_claims>\n{_json(claims)}\n</restate_claims>"
        )
        data = run_agent(gateway, None, run_id, case_id, role, content,
                         output_schema=claims_schema())
        drafts = _drafts(role, data, prefix="r", section=sec.name)
        return Section(name=sec.name, claims=[_claim(d) for d in drafts])

    def workpaper(state: RunState) -> dict:
        run_id, case_id = state["run_id"], state["case_id"]
        _set_step(pool, run_id, "workpaper")
        grouped: dict[str, list[Claim]] = {n: [] for n in SECTION_NAMES}
        for d in state.get("claims", []):
            grouped[d["section"]].append(_claim(d))
        sections = []
        for name in SECTION_NAMES:
            sec, withheld = guard_section(
                Section(name=name, claims=grouped[name]),
                lambda s: regenerate(run_id, case_id, s),
            )
            if withheld:
                deps.audit.append("agent:workpaper", "dossier_section_withheld", case_id,
                                  {"outcome": 200, "run_id": run_id, "section": name})
            sections.append(sec)
        supported = [(s.name, c) for s in sections for c in s.claims if c.status == "supported"]
        outline: list = []
        if supported:
            listing = [{"id": c.id, "section": s, "text": c.text} for s, c in supported]
            data = run_agent(
                gateway, None, run_id, case_id, "workpaper",
                f"<verified_claims>\n{_json(listing)}\n</verified_claims>",
                output_schema=OUTLINE_SCHEMA,
            )
            outline = data.get("sections") or []
        md = render_workpaper(case_id, run_id, outline, supported)
        dossier = Dossier(case_id=case_id, run_id=run_id, sections=sections, workpaper_md=md)
        return {"dossier": dossier.model_dump(mode="json")}

    g = StateGraph(RunState)
    g.add_node("triage", drafting("triage", "triage_claims",
                                  lambda s: _finding_block(s["finding"]), triage_schema()))
    g.add_node("invoice_document", drafting("invoice_document", "invoice_claims", downstream))
    g.add_node("vendor", drafting("vendor", "vendor_claims", downstream))
    g.add_node("critic", critic)
    g.add_node("workpaper", workpaper)
    g.add_edge(START, "triage")
    g.add_conditional_edges("triage", route, ["invoice_document", "vendor"])
    g.add_edge("invoice_document", "critic")  # critic runs once both parallel branches finish
    g.add_edge("vendor", "critic")
    g.add_edge("critic", "workpaper")
    g.add_edge("workpaper", END)
    return g.compile(checkpointer=checkpointer)


# ---- job handler -------------------------------------------------------------------------


def record_failure(pool, audit: AuditLog, run_id: str, error: str) -> bool:
    """Mark the run failed and audit it once; never for a run that already has a dossier."""
    with pool.connection() as conn:
        row = conn.execute(
            "UPDATE agent_runs SET error = %s, updated_at = now() WHERE run_id = %s"
            " AND error IS NULL AND NOT EXISTS (SELECT 1 FROM dossiers WHERE run_id = %s)"
            " RETURNING case_id",
            (error, run_id, run_id),
        ).fetchone()
        if row is None:
            return False
        with bound(conn):
            audit.append(WORKER_ACTOR, "dossier_run_failed", row["case_id"],
                         {"outcome": 200, "run_id": run_id, "error": error})
    return True


def record_expired(pool, audit: AuditLog, job_row: dict) -> None:
    """``claim(on_expired_final=...)`` hook: the worker died on the final attempt."""
    payload = job_row.get("payload") or {}
    if job_row.get("kind") == "dossier" and payload.get("run_id"):
        record_failure(pool, audit, str(payload["run_id"]), WORKER_GONE)


def _store(pool, audit: AuditLog, run_id: str, case_id: str, dossier: dict) -> None:
    with pool.connection() as conn:
        tokens = conn.execute(
            "SELECT tokens_used FROM agent_runs WHERE run_id = %s FOR UPDATE", (run_id,)
        ).fetchone()["tokens_used"]
        inserted = conn.execute(
            "INSERT INTO dossiers (run_id, case_id, body, workpaper_md) VALUES (%s, %s, %s, %s)"
            " ON CONFLICT (run_id) DO NOTHING RETURNING run_id",
            (run_id, case_id, Jsonb(dossier), dossier["workpaper_md"]),
        ).fetchone()
        if inserted is not None:
            with bound(conn):
                audit.append(WORKER_ACTOR, "dossier_run_succeeded", case_id,
                             {"outcome": 200, "run_id": run_id, "tokens": int(tokens)})


def run_dossier(job: Job, deps: PipelineDeps) -> None:
    run_id = str(job.payload["run_id"])
    pool = deps.pool
    with pool.connection() as conn:
        run = conn.execute(
            "SELECT case_id, error, EXISTS (SELECT 1 FROM dossiers d WHERE d.run_id = r.run_id)"
            " AS done FROM agent_runs r WHERE run_id = %s",
            (run_id,),
        ).fetchone()
    if run is None:
        log.warning("dossier job %s names unknown run %s", job.id, run_id)
        return
    if run["error"] is not None or run["done"]:
        return
    case_id = run["case_id"]
    config = {"configurable": {"thread_id": run_id}}
    graph = build_graph(deps, deps.checkpointer)
    try:
        if deps.checkpointer.get_tuple(config) is None:
            case = CaseStore(pool).get(case_id)
            if case is None:
                raise LookupError(f"case {case_id} not found")
            start = {"run_id": run_id, "case_id": case_id, "finding": run_input(case.finding)}
            state = graph.invoke(start, config)
        else:
            state = graph.invoke(None, config)  # resume: completed nodes are not re-run
    except Exception as exc:
        for kind, message in TERMINAL:
            if isinstance(exc, kind):
                record_failure(pool, deps.audit, run_id, message)
                return
        if job.attempts >= MAX_ATTEMPTS:
            record_failure(pool, deps.audit, run_id, RETRIES_EXHAUSTED)
        raise
    _store(pool, deps.audit, run_id, case_id, state["dossier"])
