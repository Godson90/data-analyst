"""Pilot synthetic-data load job: generate, attest, detect, load, seed cases.

    python -m scripts.pilot_load --url URL --users-json ENV_VAR_NAME --workdir DIR [--replace | --if-empty]

``ENV_VAR_NAME`` names an environment variable holding the user directory JSON (the
``USER_DIRECTORY_JSON`` format); its contents are never printed. Cases are assigned round-robin
to the directory's auditors. Only synthetic data is generated and loaded. Runs with
``APP_ENV=pilot`` (or ``prod``); dev, unset and other values are refused.

Without ``--replace`` the job refuses when ``src_*`` already holds rows. ``--replace`` reloads
``src_*`` only while no case exists (cases are audit evidence tied to their extract; refused
otherwise). ``--if-empty`` (the deployed job's argument, so every start is safe) exits 0 with
"already loaded" when source data exists and loads only when it is empty. The job never migrates (the bootstrap job owns DDL) and writes only to a fresh
subdirectory of ``--workdir``.
"""

from __future__ import annotations

import argparse
import os
import tempfile
from datetime import date
from pathlib import Path

from api.cases import CaseStore, _assign_round_robin
from api.users import UserDirectory
from db.documents import load_documents
from db.migrate import MIGRATIONS_DIR
from db.pool import make_pool
from db.source import latest_extract_id, load_inputs_to_db
from detection.run import load_inputs, read_findings, run_detection, write_run
from scripts.bootstrap_db import require_job_env
from scripts.synth import attest_outputs, generate, write_dataset, write_generator_manifest
from scripts.synth_docs import generate_documents

SEED = 7
SOURCE = "synthetic pilot"
LOADED_BY = "system:pilot-loader"
_SRC_TABLES = ("src_payments", "src_vendors", "src_employees", "src_exclusions", "src_manifest")


def _source_rows(pool) -> int:
    with pool.connection() as conn:
        return sum(conn.execute(f"SELECT count(*) AS n FROM {t}").fetchone()["n"]
                   for t in _SRC_TABLES)


def _require_migrated(pool) -> None:
    """The bootstrap job owns DDL: refuse (never migrate) when a migration is missing."""
    expected = {p.name.split("_", 1)[0] for p in MIGRATIONS_DIR.glob("*.sql")}
    with pool.connection() as conn:
        exists = conn.execute("SELECT to_regclass('public.schema_migrations') AS t").fetchone()["t"]
        applied = ({r["version"] for r in conn.execute("SELECT version FROM schema_migrations")}
                   if exists else set())
    pending = sorted(expected - applied)
    if pending:
        raise SystemExit(f"pending migrations: {', '.join(pending)}; run the bootstrap job first")


def _case_count(pool) -> int:
    with pool.connection() as conn:
        return conn.execute("SELECT count(*) AS n FROM cases").fetchone()["n"]


def _directory(var: str) -> UserDirectory:
    raw = os.environ.get(var)
    if not raw:
        raise SystemExit(f"environment variable {var} is not set")
    try:
        users = UserDirectory.from_json(raw)
    except ValueError as exc:
        raise SystemExit(f"{var} is not a valid user directory: {exc}") from exc
    if not users.auditors():
        raise SystemExit(f"the user directory in {var} has no user with the auditor role")
    return users


def pilot_load(url: str, users: UserDirectory, workdir: Path, *, replace: bool = False,
               if_empty: bool = False, payments: int = 5000) -> dict:
    pool = make_pool(url, min_size=1, max_size=2)
    try:
        _require_migrated(pool)
        if replace and _case_count(pool):
            raise SystemExit(
                "cases exist: cases are audit evidence tied to their extract, so --replace is "
                "refused; a full reload needs a fresh database")
        if _source_rows(pool) and not replace:
            if if_empty:
                return {"skipped": True}
            raise SystemExit("source data is already loaded; pass --replace to reload it")
        workdir = Path(workdir)
        workdir.mkdir(parents=True, exist_ok=True)
        workdir = Path(tempfile.mkdtemp(dir=workdir, prefix="pilot-load-"))
        data_dir, docs_dir, runs_dir = workdir / "data", workdir / "docs", workdir / "runs"
        data = generate(SEED, payments)
        write_dataset(data, data_dir, seed=SEED)
        truth_docs = generate_documents(data, seed=SEED, out_dir=docs_dir)
        truth_docs.to_csv(data_dir / "truth_documents.csv", index=False)
        write_generator_manifest(data_dir, name="scripts.synth", seed=SEED,
                                 row_counts={k: len(v) for k, v in data.items()})
        attest_outputs(data_dir, docs_dir)  # raises on any finding; also written beside docs
        result = run_detection(load_inputs(data_dir))
        run_dir = write_run(result, runs_dir)
        load_inputs_to_db(pool, data_dir, result.manifest, source=SOURCE,
                          as_of=date.today(), loaded_by=LOADED_BY)
        n_docs = load_documents(pool, docs_dir, loaded_by=LOADED_BY)
        extract_id = latest_extract_id(pool)
        findings = read_findings(run_dir)
        CaseStore.from_findings(
            pool, findings,
            _assign_round_robin([f.finding_id for f in findings], users.auditors()),
            extract_id=extract_id)
        return {"findings": len(findings), "documents": n_docs, "extract_id": str(extract_id)}
    finally:
        pool.close()


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--url", required=True)
    ap.add_argument("--users-json", required=True, metavar="ENV_VAR_NAME",
                    help="name of the environment variable holding the user directory JSON")
    ap.add_argument("--workdir", required=True, type=Path)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--replace", action="store_true")
    mode.add_argument("--if-empty", action="store_true",
                      help="exit 0 without loading when source data already exists")
    ap.add_argument("--payments", type=int, default=5000, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    require_job_env()
    users = _directory(args.users_json)
    out = pilot_load(args.url, users, args.workdir, replace=args.replace,
                     if_empty=args.if_empty, payments=args.payments)
    if out.get("skipped"):
        print("source data already loaded; nothing to do (--if-empty)")
        return
    print(f"pilot load done: {out['findings']} findings, {out['documents']} documents, "
          f"extract {out['extract_id']}")


if __name__ == "__main__":
    main()
