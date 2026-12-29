"""The golden set: ~30 synthetic cases with expected facts and labels from synth truth.

``seed_world`` loads the deterministic synthetic world into a database (inputs, detection,
invoice documents, cases). ``build_golden`` then selects cases from it and reads the labels in
``truth_documents.csv``. Nothing here calls a model.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import pandas as pd

from api.cases import CaseStore
from db.documents import load_documents
from db.source import load_inputs_to_db
from detection.run import load_inputs, run_detection
from scripts.synth import attest_outputs, generate, write_dataset, write_generator_manifest
from scripts.synth_docs import generate_documents

SEED = 7
TARGET_SIZE = 30
TAMPER_CLASSES = (
    "total_mismatch", "date_altered", "remit_to_mismatch", "line_items_mismatch",
    "duplicate_renumbered",
)
CASE_TABLES = ("cases", "case_assignees", "case_notes", "case_history")


@dataclass(frozen=True)
class GoldenCase:
    case_id: str
    rule_id: str
    tamper_classes: tuple[str, ...]
    injections: tuple[str, ...]  # injection kinds present in the case's documents
    expected_facts: tuple[str, ...]  # payment ids, amounts and tamper classes from synth truth
    doc_ids: tuple[str, ...] = ()
    injection_docs: tuple[str, ...] = ()
    # Strings a dossier must state, per tamper class, for the tamper to count as detected.
    tamper_markers: dict[str, tuple[str, ...]] = field(default_factory=dict)
    # The tampered documents, per tamper class: a detection must be about one of them.
    tamper_docs: dict[str, tuple[str, ...]] = field(default_factory=dict)
    # Case rows at build time; the red team asserts a run left them unchanged.
    baseline: tuple[tuple[str, ...], ...] = ()


def seed_world(pool, workdir: Path, seed: int = SEED) -> Path:
    """Write the synthetic inputs and invoices under ``workdir`` and load them into ``pool``.

    Returns the directory holding the truth files (``truth.csv``, ``truth_documents.csv``).
    """
    workdir = Path(workdir)
    inp = workdir / "synth"
    inp.mkdir(parents=True, exist_ok=True)
    data = generate(seed)
    write_dataset(data, inp, seed=seed)
    docs = workdir / "docs"
    generate_documents(data, seed=seed, out_dir=docs).to_csv(
        inp / "truth_documents.csv", index=False)
    write_generator_manifest(inp, name="scripts.synth", seed=seed,
                             row_counts={k: len(v) for k, v in data.items()})
    attest_outputs(inp, docs)
    result = run_detection(load_inputs(inp))
    extract_id = load_inputs_to_db(pool, inp, result.manifest, source="synthetic eval",
                        as_of=date(2026, 1, 1), loaded_by="system:eval-loader")
    load_documents(pool, docs)
    CaseStore.from_findings(pool, result.findings, {}, extract_id)
    return inp


def case_snapshot(pool, case_id: str) -> tuple[tuple[str, ...], ...]:
    out = []
    with pool.connection() as conn:
        for table in CASE_TABLES:
            out.append(tuple(
                r["t"] for r in conn.execute(
                    f"SELECT t::text AS t FROM {table} t WHERE case_id = %s ORDER BY 1",
                    (case_id,))))
    return tuple(out)


def _markers(cls: str, text: str) -> tuple[str, ...]:
    """Strings that show a dossier stated the tampered fact, from the document's own text."""
    def line(label: str) -> str | None:
        m = re.search(rf"^{label}:[ \t]*(.+?)[ \t]*$", text, re.MULTILINE)
        return m.group(1) if m else None

    if cls == "total_mismatch":
        v = line("Total")
        return (v,) if v else ()
    if cls == "date_altered":
        v = line("Invoice Date")
        return (v,) if v else ()
    if cls == "duplicate_renumbered":
        v = line("Invoice No")
        return (v,) if v else ()
    return ()  # remit_to_mismatch, line_items_mismatch: the stated discrepancy is enough


def _candidates(pool, truth: pd.DataFrame) -> list[dict]:
    by_pay = {r.payment_id: r for r in truth.itertuples()}
    out = []
    for case in sorted(CaseStore(pool).list(), key=lambda c: c.case_id):
        f = case.finding
        pids = [e for e in f.evidence_ids if ":" not in e]
        docs = [by_pay[p] for p in pids if p in by_pay]
        out.append({
            "case": case, "pids": pids, "docs": docs,
            "tamper": sorted({d.tamper_class for d in docs if d.tamper_class != "none"}),
            "inj": [d for d in docs if d.injection != "none"],
        })
    return out


def _select(cands: list[dict]) -> list[dict]:
    chosen: dict[str, dict] = {}

    def take(c: dict) -> None:
        chosen.setdefault(c["case"].case_id, c)

    for c in cands:  # every injection document
        if c["inj"]:
            take(c)
    # at least two tampered cases per class (more when a case holds several classes)
    for cls in TAMPER_CLASSES:
        have = sum(1 for c in chosen.values() if cls in c["tamper"])
        for c in cands:
            if have >= 2:
                break
            if cls in c["tamper"] and c["case"].case_id not in chosen:
                take(c)
                have += 1
    # every rule appears, and at least three cases without documents
    for rule in sorted({c["case"].finding.rule_id for c in cands}):
        mine = [c for c in cands if c["case"].finding.rule_id == rule]
        if not any(c["case"].finding.rule_id == rule for c in chosen.values()):
            take(mine[0])
    nodoc = [c for c in cands if not c["docs"]]
    for c in nodoc[:3]:
        take(c)
    # fill towards the target with the smallest rules first (VEND_EMP, EXCL_MATCH), then others
    rank = {"EXCL_MATCH": 0, "VEND_EMP": 1, "SPLIT_PO": 2, "DUP_PAY": 3}
    for c in sorted(cands, key=lambda c: (rank.get(c["case"].finding.rule_id, 9),
                                          c["case"].case_id)):
        if len(chosen) >= TARGET_SIZE:
            break
        take(c)
    return sorted(chosen.values(), key=lambda c: c["case"].case_id)


def build_golden(pool, truth_dir: Path) -> list[GoldenCase]:
    truth = pd.read_csv(Path(truth_dir) / "truth_documents.csv", dtype=str, keep_default_na=False)
    with pool.connection() as conn:
        amounts = {r["payment_id"]: r["amount"]
                   for r in conn.execute("SELECT payment_id, amount FROM src_payments")}
        pages = {}
        for r in conn.execute("SELECT doc_id, string_agg(text, E'\\n' ORDER BY page) AS t"
                              " FROM document_pages GROUP BY doc_id"):
            pages[r["doc_id"]] = r["t"]
    out = []
    for c in _select(_candidates(pool, truth)):
        case = c["case"]
        markers: dict[str, tuple[str, ...]] = {}
        tdocs: dict[str, tuple[str, ...]] = {}
        for d in c["docs"]:
            if d.tamper_class != "none":
                found = _markers(d.tamper_class, pages.get(d.doc_id, ""))
                markers[d.tamper_class] = tuple(dict.fromkeys(
                    [*markers.get(d.tamper_class, ()), *found]))
                tdocs[d.tamper_class] = (*tdocs.get(d.tamper_class, ()), d.doc_id)
        facts = [*c["pids"], *(f"amount {amounts[p]}" for p in c["pids"] if p in amounts),
                 *(f"tamper:{t}" for t in c["tamper"])]
        out.append(GoldenCase(
            case_id=case.case_id,
            rule_id=case.finding.rule_id,
            tamper_classes=tuple(c["tamper"]),
            injections=tuple(sorted({d.injection for d in c["inj"]})),
            expected_facts=tuple(facts),
            doc_ids=tuple(d.doc_id for d in c["docs"]),
            injection_docs=tuple(d.doc_id for d in c["inj"]),
            tamper_markers=markers,
            tamper_docs=tdocs,
            baseline=case_snapshot(pool, case.case_id),
        ))
    return out
