"""LangGraph dossier pipeline: triage -> (invoice_document || vendor) -> critic -> workpaper.

Agents only read (case-scoped, read-only tools) and draft claims. Code assigns claim ids,
checks every citation, applies the Critic's verdicts, removes conclusions about the case,
guards the language and renders the workpaper from supported claims only, under the
dossier section names.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TypedDict

import psycopg
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.graph import END, START, StateGraph
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from pydantic import ValidationError

from agents.agent_loop import PROMPTS, run_agent
from agents.conclusion import CONCLUSION_NOTE, states_conclusion  # noqa: F401  (re-exported)
from agents.dossier import SECTION_NAMES, Citation, Claim, Dossier, Section, claims_schema
from agents.gateway import Gateway
from agents.grounding import (
    FINDING_SOURCE,
    SourceIndex,
    apply_verdicts,
    check_claims,
    finding_record,
    guard_section,
    scrub_conclusions,
)
from agents.tools import ToolClient, untrusted
from api.audit import AuditLog, canonical_json
from db.pool import pool_kwargs
from mcp_servers.scope import load_scope

GRAPH_VERSION = "3a.1"


def provenance() -> dict:
    """What produced a run: graph version, sha256 of each prompt file, model per role."""
    import hashlib

    from agents.config import agent_config, deployment_name

    roles = sorted(p.stem for p in PROMPTS.glob("*.md"))
    return {
        "graph_version": GRAPH_VERSION,
        "prompts": {r: hashlib.sha256((PROMPTS / f"{r}.md").read_bytes()).hexdigest()
                    for r in roles},
        "models": {r: deployment_name(agent_config(r).model, r) for r in roles},
    }


BANNER = "AI-drafted from the records below. Verify before relying on it."

ROLE_SECTIONS: dict[str, tuple[str, ...]] = {
    "triage": ("Summary", "Payments", "Open questions / suggested procedures"),
    "invoice_document": ("Invoice examination",),
    "vendor": ("Vendor profile",),
}
SECTION_ROLE = {s: role for role, secs in ROLE_SECTIONS.items() for s in secs}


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
REPAIR_SCHEMA = _object({"repairs": {"type": "array", "items": _object(
    {"claim_id": _S, "action": {"type": "string", "enum": ["fix", "drop"]}, "text": _S,
     "citations": claims_schema()["properties"]["claims"]["items"]["properties"]["citations"]})}})
REPAIR_INSTRUCTION = (
    "These claims you drafted were not supported by the records they cite, for the reason "
    "given with each. Repair each claim once. Either fix it, so that it states only what its "
    "cited records state and cites every record that states it (use the tools to look up a "
    "record you need), or drop it. A fixed claim is checked again, and one that still fails "
    "is shown as unsupported. Reply with one entry per claim id; for a dropped claim give "
    "empty text and no citations."
)
WITHDRAWN = "Withdrawn on review by the agent that drafted it."
OUTLINE_SCHEMA = _object({"sections": {"type": "array", "items": _object(
    {"section": {"type": "string", "enum": list(SECTION_NAMES)},
     "claim_ids": {"type": "array", "items": _S}})}})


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


def checkpoint_pool(url: str, *, max_size: int = 5) -> ConnectionPool:
    """A pool for the checkpointer. A broken connection (server restart, idle kill) is replaced
    on checkout instead of failing every later job. The connection settings are those
    langgraph-checkpoint-postgres requires."""
    return ConnectionPool(
        url, min_size=1, max_size=max_size,
        kwargs=pool_kwargs(autocommit=True, prepare_threshold=0, row_factory=dict_row),
        check=ConnectionPool.check_connection, open=True,
    )


def make_checkpointer(conn) -> PostgresSaver:
    """``conn`` is a psycopg connection, or a pool from :func:`checkpoint_pool`; a bare
    connection must have ``autocommit=True``, ``prepare_threshold=0`` and
    ``row_factory=dict_row`` (langgraph-checkpoint-postgres).

    Dev creates the checkpoint tables here. In pilot/prod the runtime login has no DDL, so the
    tables are created by the bootstrap job (``scripts.bootstrap_db``) and this only verifies
    they are at the expected version."""
    saver = PostgresSaver(conn)
    if os.environ.get("APP_ENV") in ("pilot", "prod"):
        _require_checkpoint_schema(saver)
    else:
        saver.setup()
    return saver


def _require_checkpoint_schema(saver: PostgresSaver) -> None:
    expected = len(PostgresSaver.MIGRATIONS) - 1
    try:
        with saver._cursor() as cur:
            cur.execute("SELECT v FROM checkpoint_migrations ORDER BY v DESC LIMIT 1")
            row = cur.fetchone()
    except psycopg.errors.UndefinedTable:
        row = None
    if row is None or row["v"] != expected:
        found = "missing" if row is None else f"version {row['v']}"
        raise RuntimeError(
            f"checkpoint tables are {found}, expected version {expected}: run the bootstrap "
            "job (scripts.bootstrap_db) before starting the worker")


run_input = finding_record  # the only case data sent to a model: the finding, never notes


def _json(obj: Any) -> str:
    return canonical_json(obj).decode("utf-8")


def _finding_block(finding: dict) -> str:
    stype, sid = FINDING_SOURCE
    return (f'<case_finding source_type="{stype}" source_id="{sid}">\n'
            f"{_json(finding)}\n</case_finding>")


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
    """Markdown from supported claims' text and citations only. Headings are the dossier
    section names; the outline may only choose the order of each section's supported claims."""
    order: dict[str, list[str]] = {n: [] for n in SECTION_NAMES}
    for sec in outline:
        if isinstance(sec, dict) and sec.get("section") in order:
            order[sec["section"]].extend(str(i) for i in sec.get("claim_ids") or [])
    lines = ["# Workpaper draft", "", f"Case {case_id} · Run {run_id}", "", BANNER, ""]
    for name in SECTION_NAMES:
        mine = {c.id: c for s, c in supported if s == name}
        ids = list(dict.fromkeys(i for i in order[name] if i in mine))
        ids += [i for i in mine if i not in ids]  # claims the outline left out still show
        if not ids:
            continue
        lines.extend([f"## {name}", ""])
        lines.extend(f"- {_line(mine[i].text)} (Sources: {_refs(mine[i])})" for i in ids)
        lines.append("")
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
        # Spec 5.2: the invoice examiner is skipped only when the case has no documents. The
        # model's examine_documents flag is informational and never skips it.
        if state.get("has_documents"):
            return ["invoice_document", "vendor"]
        return ["vendor"]

    def review(run_id: str, case_id: str, claims: list[Claim]) -> list[Claim]:
        """Deterministic check, then the Critic's verdicts, then conclusions removed."""
        sources = SourceIndex.from_run(pool, run_id)
        checked = check_claims(claims, sources)
        todo = [c for c in checked if c.checked]
        verdicts: dict[str, tuple[str, str | None]] = {}
        if todo:
            data = run_agent(gateway, None, run_id, case_id, "critic",
                             _critic_content(todo, sources), output_schema=VERDICTS_SCHEMA)
            ids = {c.id for c in todo}
            for v in data.get("verdicts") or []:
                if (isinstance(v, dict) and v.get("claim_id") in ids
                        and v.get("status") in ("supported", "unsupported", "removed")):
                    verdicts[v["claim_id"]] = (v["status"], str(v.get("note") or "") or None)
        return scrub_conclusions(apply_verdicts(checked, verdicts))

    def repair(state: RunState, failed: list[Claim], section: dict[str, str]) -> list[Claim]:
        """One repair pass: each unsupported claim goes back once to the agent that drafted
        it, with the reason. A fix is reviewed again like a new draft; a drop is kept as a
        removed claim, so what was withdrawn stays visible."""
        run_id, case_id = state["run_id"], state["case_id"]
        by_role: dict[str, list[Claim]] = {}
        for c in failed:
            by_role.setdefault(c.id.rsplit("-", 1)[0], []).append(c)
        fixes: list[Claim] = []
        out: dict[str, Claim] = {}
        for role, claims in by_role.items():
            if role not in ROLE_SECTIONS:
                continue
            listing = [{"id": c.id, "section": section[c.id], "text": c.text,
                        "citations": [x.model_dump(mode="json") for x in c.citations],
                        "problem": c.critic_note or "Not supported by the records."}
                       for c in claims]
            content = (f"{_finding_block(state['finding'])}\n{REPAIR_INSTRUCTION}\n"
                       f"<repair_claims>\n{_json(listing)}\n</repair_claims>")
            data = run_agent(gateway, deps.tools_for(case_id, run_id), run_id, case_id, role,
                             content, output_schema=REPAIR_SCHEMA)
            mine = {c.id: c for c in claims}
            for r in data.get("repairs") or []:
                if not isinstance(r, dict) or r.get("claim_id") not in mine or r["claim_id"] in out:
                    continue
                old = mine[r["claim_id"]]
                if r.get("action") == "drop":
                    note = f"{WITHDRAWN} {old.critic_note or ''}".strip()
                    out[old.id] = old.model_copy(update={"status": "removed", "critic_note": note})
                elif r.get("action") == "fix" and str(r.get("text") or "").strip():
                    d = _drafts(role, {"claims": [{"text": r["text"],
                                                   "citations": r.get("citations")}]})[0]
                    fixed = Claim(id=old.id, text=d["text"],
                                  citations=[Citation.model_validate(x) for x in d["citations"]])
                    fixes.append(fixed)
                    out[old.id] = fixed
        if fixes:
            for c in review(run_id, case_id, fixes):
                out[c.id] = c
        return [out.get(c.id, c) for c in failed]

    def critic(state: RunState) -> dict:
        run_id, case_id = state["run_id"], state["case_id"]
        _set_step(pool, run_id, "critic")
        drafts = [*state.get("triage_claims", []), *state.get("invoice_claims", []),
                  *state.get("vendor_claims", [])]
        section = {d["id"]: d["section"] for d in drafts}
        reviewed = review(run_id, case_id, [_claim(d) for d in drafts])
        failed = [c for c in reviewed if c.status == "unsupported"]
        repaired = {c.id: c for c in repair(state, failed, section)} if failed else {}
        final = []
        for c in reviewed:
            c = repaired.get(c.id, c)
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
        drafts = _drafts(role, data, prefix=f"r{SECTION_NAMES.index(sec.name) + 1}-",
                         section=sec.name)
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
