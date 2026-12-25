# Phase 2 Plan A — Production Foundation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move cases, notes, history, the audit log and the detection inputs into Postgres, add a background job queue with a fixed worker pool, add the audit "Changes" filter with a cached chain check, and prove 300 concurrent users with a load test.

**Architecture:** Postgres 17 via `psycopg` 3 (sync) and `psycopg_pool`; plain numbered SQL migrations. The existing `AuditLog` and `CaseStore` classes keep their public methods but are re-implemented on Postgres; a case change and its audit record commit in one transaction (the store binds its connection in a context variable that `AuditLog.append` joins). The queue is a `jobs` table claimed with `FOR UPDATE SKIP LOCKED`.

**Tech Stack:** Python 3.12, FastAPI, psycopg 3 + psycopg_pool, Postgres 17 (Docker locally, GitHub Actions service in CI), Locust, Bicep, Next.js 16.5 (audit page only).

**Spec:** `docs/superpowers/specs/2026-12-25-phase-2-agents-design.md` (§4 Part A, §7 item 1, §8 user decisions).

## Global Constraints

- Postgres 17. Access only through `psycopg` 3 with `psycopg_pool.ConnectionPool`; handlers stay synchronous.
- Migrations are plain SQL files `db/migrations/NNNN_<name>.sql`, applied in order by `python -m db.migrate`, recorded in `schema_migrations`.
- **Contracts frozen:** every existing endpoint keeps its path, auth rules, status codes and response JSON. API tests in `tests/api/test_cases_api.py`, `test_workbench_api.py`, `test_stats.py`, `test_users.py`, `test_auth.py`, `test_evidence.py` change only in fixtures/setup, never in assertions about API behaviour.
- Audit record fields stay exactly `seq, ts, actor, action, target, detail, prev_hash, hash`; `hash = sha256(canonical_json(record without "hash"))`; first `prev_hash` is `"0" * 64`. `canonical_json` and `FORBIDDEN_DETAIL_KEYS` are unchanged.
- Reads stay audited. A state change and its audit record commit atomically or not at all.
- Money is `Decimal` on the server and a decimal string over the wire; never float.
- Sensitive fields (bank accounts, addresses, phones, employee names) never leave `api/evidence.py` through any API response (existing rule; unchanged).
- Tests needing a database read `DATABASE_URL`; if it is unset they fail with the message `DATABASE_URL is not set: start Postgres with 'docker compose up -d db'` (never skip silently).
- Local Postgres: `docker compose` service `db`, image `postgres:17`, host port `5433`, user/password `audit`/`audit`, database `audit`. Test URL: `postgresql://audit:audit@127.0.0.1:5433/audit_test`.
- New dependencies are pinned with `==` to the newest release on PyPI at install time, matching `pyproject.toml` style; `pip-audit` must stay clean.
- Never read `.env` files. Never run `az login` / `az deployment`. Never commit `package.json`, `package-lock.json`, `.mcp.json` or `.playwright-mcp/` at the repo root.
- Commit trailer for subagent commits: `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`.

## Review Focus

1. Two API worker processes appending audit records at the same moment → `seq` stays gap-free and unique, `verify()` passes (Task 2 test `test_concurrent_appends_from_separate_pools_are_gap_free`).
2. Two users dispositioning the same case at the same moment → exactly one succeeds, the other gets 409, and the audit log holds exactly one 200 `disposition` record for it (Task 3 test `test_concurrent_dispositions_one_wins`).
3. A second API worker starting against an already-seeded database, or two starting at once → cases and their state are preserved, never re-seeded or duplicated (Task 4 test `test_seed_is_idempotent_under_concurrent_start`).
4. The audit write fails during a change → 500 "Internal error; no change was made" and neither the change nor a 200 audit record is stored (Task 3 test `test_audit_failure_rolls_back_change`).
5. A worker dies mid-job → the job is reclaimed after its lease expires, never runs on two workers at once, and is marked `failed` after 3 attempts (Task 6 tests `test_expired_lease_is_reclaimed`, `test_claim_is_exclusive_under_concurrency`, `test_third_failure_is_final`).

---

### Task 1: Postgres scaffolding, migrations and test fixtures

**Files:**
- Create: `docker-compose.yml`, `db/__init__.py`, `db/pool.py`, `db/migrate.py`, `db/tx.py`, `db/migrations/0001_cases_audit.sql`, `tests/conftest.py`, `tests/db/test_migrate.py`, `tests/db/test_tx.py`
- Modify: `pyproject.toml` (deps `psycopg[binary]`, `psycopg-pool`; `[tool.setuptools.packages.find] include` adds `db*`), `.github/workflows/ci.yml` (python job: `services.postgres` image `postgres:17`, env `DATABASE_URL`), `README.md` (Development: start Postgres)

**Interfaces:**
- Produces:
  - `db.pool.make_pool(url: str, *, min_size: int = 1, max_size: int = 10) -> psycopg_pool.ConnectionPool` (opened, `autocommit=False`, row factory `dict_row`)
  - `db.migrate.migrate(pool) -> list[str]` (returns versions newly applied); `python -m db.migrate --url URL`
  - `db.tx.current_connection: ContextVar[psycopg.Connection | None]`; `db.tx.bound(conn)` context manager that sets/resets it
  - pytest fixtures in `tests/conftest.py`: `database_url` (session), `pg_pool` (session; runs `migrate`), `clean_db` (function; `TRUNCATE` every app table `RESTART IDENTITY CASCADE` except `schema_migrations`, and re-inserts the `audit_head` genesis row)
- Schema `0001`: `cases(case_id text pk, finding jsonb not null, state text not null, confirmed_by text, referred_by text)`, `case_assignees(case_id fk, user_id, pk(case_id,user_id))`, `case_history(id bigserial pk, case_id fk, entry jsonb not null)`, `case_notes(id bigserial pk, case_id fk, author, created_at timestamptz, text)`, `audit_log(seq bigint pk, ts text, actor, action, target, detail jsonb, prev_hash text, hash text, kind text not null)`, `audit_head(id int pk check (id = 1), seq bigint not null, hash text not null)` seeded `(1, 0, '0'*64)`.

- [ ] **Step 1: Write failing tests** in `tests/db/test_migrate.py`:
  - `test_migrate_applies_all_then_nothing`: on a fresh database `migrate(pool)` returns `["0001"]`; a second call returns `[]`.
  - `test_schema_has_core_tables`: `information_schema.tables` contains `cases, case_assignees, case_history, case_notes, audit_log, audit_head, schema_migrations`.
  - `test_audit_head_starts_at_genesis`: `SELECT seq, hash FROM audit_head` == `(0, "0"*64)`.
  and `tests/db/test_tx.py::test_bound_sets_and_resets` (inside `bound(conn)` `current_connection.get() is conn`; after, `None`).
  (Fresh database for the migrate test: create and drop a throwaway database `audit_migrate_test` from the `database_url` connection.)
- [ ] **Step 2: Run** `docker compose up -d db` then `DATABASE_URL=postgresql://audit:audit@127.0.0.1:5433/audit_test .venv/bin/pytest tests/db -v` — expect FAIL (module `db` missing). The `audit_test` database is created by `tests/conftest.py` if absent.
- [ ] **Step 3: Implement** the files above. `migrate` takes a Postgres advisory lock (`pg_advisory_lock(7262001)`) for its duration so concurrent starters don't race.
- [ ] **Step 4: Run** `pytest tests/db -v` — PASS; full `pytest -q` still PASS (old tests untouched); `ruff check .` clean.
- [ ] **Step 5: Commit** `feat(db): Postgres scaffolding, migrations and test fixtures`.

---

### Task 2: Postgres audit log with kinds and cached verify

**Files:**
- Modify: `api/audit.py` (replace the JSONL class; keep `GENESIS_HASH`, `FORBIDDEN_DETAIL_KEYS`, `canonical_json`, `_record_hash`)
- Create: `db/export_audit.py`
- Rewrite: `tests/api/test_audit.py` (file-specific tests — partial tail line, newline isolation — are replaced by the Postgres equivalents below; ruling recorded because the spec's "assertions unchanged" applies to API contract tests)

**Interfaces:**
- Consumes: `db.pool`, `db.tx.current_connection`, `clean_db`.
- Produces (`api.audit`):
  - `class AuditLog: __init__(self, pool)`; `append(actor: str, action: str, target: str, detail: dict) -> dict`; `head() -> tuple[int, str]`; `read(limit: int = 50, before: int | None = None, kind: str = "all") -> list[dict]` (newest first; `limit` 1–200 else `ValueError`; `kind` in `{"all","changes","denied","agent"}` else `ValueError`; records returned without the `kind` column); `verify(expected_head: tuple[int, str] | None = None) -> tuple[bool, int | None]`.
  - `CHANGE_ACTIONS = frozenset({"disposition", "assignment", "add_note", "referral", "dossier_run_requested", "dossier_run_succeeded", "dossier_run_failed"})`
  - `audit_kind(actor: str, action: str, detail: dict) -> str`: `"agent"` if `actor.startswith("agent:")`; else `"denied"` if `detail.get("outcome") in (401, 403, 404)`; else `"changes"` if `action in CHANGE_ACTIONS and detail.get("outcome") == 200`; else `"read"`.
  - `python -m db.export_audit --url URL --out FILE` writes the chain as JSON Lines, one canonical record per line, ascending `seq`.
- Behaviour: `append` uses `current_connection.get()` if set (joins the caller's transaction, no commit), else takes a pool connection and commits. Either way it runs `SELECT seq, hash FROM audit_head WHERE id = 1 FOR UPDATE`, inserts `seq + 1`, updates the head. `verify()` caches `(head, result)` and recomputes only when `head()` differs; when `expected_head` is given it is checked against the cached scan's hashes.

- [ ] **Step 1: Write failing tests** in `tests/api/test_audit.py` (all use `clean_db`):
  - `test_chain_verifies` — same assertions as today's version (seq 1,2; genesis prev_hash; `{"amount": "12.50"}` stored form; UTC `ts`; exact field set; hash formula), reading the record back via `read()`.
  - `test_edit_delete_reorder_detected` — parametrized over: `UPDATE audit_log SET detail = '{"i":999}' WHERE seq=2` → `(False, 2)`; `DELETE ... WHERE seq=2` → `(False, 2)`; swap `hash`/`prev_hash` of seq 2 and 3 → `(False, 2)`. Use a fresh `AuditLog` per check so the cache can't mask it.
  - `test_truncation_detected_only_against_anchor` — after 4 appends take `anchor = head()`, delete seq 4 *and* reset `audit_head` to seq 3; fresh instance: `verify() == (True, None)`, `verify(expected_head=anchor) == (False, 4)`.
  - `test_credential_keys_refused` — `detail={"Token": "x"}` and nested `{"a": [{"password": 1}]}` raise `ValueError`; nothing stored.
  - `test_read_pagination_and_limits` — 5 appends; `read(limit=2)` seqs `[5,4]`; `read(limit=2, before=4)` `[3,2]`; `limit=0` and `201` raise.
  - `test_kind_classification_and_filter` — append (`auditor-1`,`read_case`, outcome 200), (`auditor-1`,`disposition`, 200), (`auditor-2`,`disposition`, 403), (`anonymous`,`auth_failed`,401), (`agent:triage`,`model_call`,200); `read(kind="changes")` → only the 200 disposition; `kind="denied"` → the 403 and 401; `kind="agent"` → the agent record; `kind="all"` → 5.
  - `test_verify_is_cached_until_head_moves` — monkeypatch the internal full-scan method to count calls: two `verify()` calls → 1 scan; after an `append` → 2 scans.
  - `test_concurrent_appends_from_separate_pools_are_gap_free` — 4 threads, each with its **own** `make_pool`, 50 appends each → `SELECT array_agg(seq ORDER BY seq)` == `1..200`; `verify() == (True, None)`.
  - `test_append_joins_bound_transaction` — inside `with pool.connection() as c, bound(c):` append then `c.rollback()` → `read()` is empty and `head() == (0, GENESIS_HASH)`.
  - `test_export_writes_canonical_jsonl` — 3 appends; export; each line `== canonical_json(record).decode()` and lines verify with the hash formula.
- [ ] **Step 2: Run** `pytest tests/api/test_audit.py -v` — FAIL.
- [ ] **Step 3: Implement** `AuditLog`, `audit_kind`, `CHANGE_ACTIONS`, `db/export_audit.py`.
- [ ] **Step 4:** Change the `audit` fixture in `tests/api/conftest.py` to `AuditLog(pg_pool)` (depending on `clean_db`) and any other `AuditLog(tmp_path …)` call sites in API tests to `AuditLog(pg_pool)`. The in-memory `CaseStore` still works with it (its hook's append commits on its own until Task 3). Run full `pytest -q` — PASS.
- [ ] **Step 5: Commit** `feat(audit): Postgres hash-chained audit log with kinds and cached verify`.

---

### Task 3: Postgres case store with atomic change + audit

**Files:**
- Modify: `api/cases.py` (keep `CaseState`, `DISPOSITION_TRANSITIONS`, `InvalidTransition`, `CaseNotFound`, `Case` dataclass, `AuditHook`; replace `CaseStore` internals), `api/main.py` (only where construction or `AuditWriteError` handling needs it), `tests/api/conftest.py` (`store` fixture), `tests/api/test_cases_api.py` and `tests/api/test_workbench_api.py` (only `CaseStore.from_findings(...)` call sites → new signature)

**Interfaces:**
- Consumes: `AuditLog(pool)` (Task 2), `db.tx.bound`, `clean_db`.
- Produces (`api.cases`):
  - `class CaseStore: __init__(self, pool)`; `seed(findings: Iterable[Finding], assignments: dict[str, set[str]]) -> int` (inserts cases whose `case_id` is absent, returns the number inserted; same `ValueError`s as today's `from_findings` for duplicate finding ids and unknown assignment ids); `classmethod from_findings(pool, findings, assignments) -> CaseStore` (= construct + `seed`); `get`, `list`, `disposition`, `approve_referral`, `add_note`, `reassign` with **today's signatures and return types** (returned `Case` objects are fresh copies).
  - `finding_to_json(f: Finding) -> dict` / `finding_from_json(d: dict) -> Finding` (amount as decimal string; evidence ids list → tuple). Round-trip must preserve `finding_id`.
- Behaviour of every mutation: one transaction; `SELECT … FROM cases WHERE case_id = %s FOR UPDATE`; validate with the existing rules; if a hook is given, call it inside `bound(conn)` with the current `Case` (so `AuditLog.append` joins the transaction); apply the change; commit. Any exception rolls back everything and propagates. `list()` must not issue one query per case (load cases, assignees, history and notes in a fixed number of queries).

- [ ] **Step 1: Write failing tests** (add to `tests/api/test_cases_api.py`, store section):
  - `test_finding_json_round_trip_preserves_id` — for each conftest finding, `finding_from_json(finding_to_json(f)) == f` and `.finding_id` equal.
  - `test_seed_skips_existing_cases` — `seed` twice with the same findings → returns 3 then 0; a disposition made between the calls survives.
  - `test_concurrent_dispositions_one_wins` — two threads call `store.disposition(a1, CaseState.confirmed, "auditor-1", "ok", audit=hook)` and `(..., CaseState.not_an_exception, ..., "dup", audit=hook)` gated on a `threading.Barrier(2)`; exactly one returns, one raises `InvalidTransition`; `audit.read(kind="all")` holds exactly one record written by the hook. (Hook = `lambda c: audit.append("auditor-1", "disposition", c.case_id, {"outcome": 200})`.)
  - `test_audit_failure_rolls_back_change` — through the API: monkeypatch `AuditLog.append` to raise only for `action == "disposition"`; `POST /cases/{a1}/disposition` → 500 `{"detail": "Internal error; no change was made"}`; case still `open`, `history == []`, no `disposition` row in `audit_log`.
  - Existing store tests (`test_store_builds_cases_from_findings`, copies, transitions, two-person rule, hook veto) pass with only the fixture change.
- [ ] **Step 2: Run** `pytest tests/api -v` — the new tests FAIL.
- [ ] **Step 3: Implement** the Postgres `CaseStore` and update fixtures/call sites (`store` fixture: `CaseStore.from_findings(pg_pool, findings, {...})` after `clean_db`).
- [ ] **Step 4: Run** full `pytest -q` — PASS with every pre-existing API assertion unchanged; `ruff check .` clean.
- [ ] **Step 5: Commit** `feat(cases): Postgres case store; change and audit commit atomically`.

---

### Task 4: Source data in Postgres, dev app on Postgres, multi-worker start

**Files:**
- Create: `db/migrations/0002_source_data.sql`, `db/source.py`, `db/load_inputs.py`, `db/reset.py`, `tests/db/test_source.py`
- Modify: `api/evidence.py` (add `EvidenceIndex.from_db`), `api/main.py` (`dev_app`), `tests/api/test_cases_api.py` (dev_app tests: setup only), `web/e2e/global-setup.ts`, `README.md` (run-locally steps)

**Interfaces:**
- Schema `0002`: `src_payments`, `src_vendors`, `src_employees`, `src_exclusions`, each with `row_no int not null` plus every CSV column as `text` (columns from `detection/schemas.py`; exclusions also `excluded_on`); unique indexes on `src_payments(payment_id)`, `src_vendors(vendor_id)`, `src_employees(employee_id)`; indexes on `src_payments(vendor_id)`, `src_payments(invoice_no)`; table `src_manifest(id int pk check (id=1), manifest jsonb not null)`.
- Produces:
  - `db.source.load_inputs_to_db(pool, input_dir: Path, manifest: dict) -> None` — validates with `detection.run.load_inputs` + `api.evidence.verify_inputs` (raises `InputMismatch`), then in one transaction replaces all `src_*` rows with the raw CSV strings (row order kept in `row_no`) and stores the manifest.
  - `db.source.read_inputs(pool) -> dict[str, pd.DataFrame]` — rows ordered by `row_no`, passed through `detection.schemas.validate_frame` exactly as `load_inputs` does, so `hash_frame` of each equals the manifest.
  - `EvidenceIndex.from_db(pool) -> EvidenceIndex` (= `EvidenceIndex(read_inputs(pool))`).
  - `python -m db.load_inputs --url URL --input DIR --run RUN_DIR`.
  - `python -m db.reset --url URL` — drops and recreates the `public` schema then migrates; refuses unless `APP_ENV=dev`.
- `dev_app()` now requires `DATABASE_URL`; startup: `migrate`; under advisory lock `7262002`: if `src_manifest` is empty, load `DEV_INPUT_DIR` against the newest run; then `CaseStore.seed(...)` with round-robin assignments (seeding inserts only absent cases); build `AuditLog(pool)`, `EvidenceIndex.from_db(pool)`. Without `DATABASE_URL` it raises `RuntimeError("DATABASE_URL must point at the dev Postgres database")`.

- [ ] **Step 1: Write failing tests** in `tests/db/test_source.py` (use a synth run built in `tmp_path` with `scripts.synth.generate` + `detection.run.run_detection`/`write_run`):
  - `test_round_trip_matches_manifest_hashes` — after `load_inputs_to_db`, `hash_frame(read_inputs(pool)[k]) == manifest["input_sha256"][k]` for all four inputs.
  - `test_evidence_from_db_equals_from_files` — for every finding of the run, `EvidenceIndex.from_db(pool).evidence(f) == EvidenceIndex(load_inputs(dir)).evidence(f)`.
  - `test_mismatched_inputs_refused` — edit one amount in `payments.csv`; `load_inputs_to_db` raises `InputMismatch`; previously loaded rows unchanged.
  - `test_reload_replaces_rows` — load twice → row counts equal the CSV row counts.
  and in `tests/api/test_cases_api.py`:
  - `test_dev_app_requires_database_url` — `APP_ENV=dev`, other env set, `DATABASE_URL` unset → `RuntimeError` with the message above.
  - `test_seed_is_idempotent_under_concurrent_start` — two threads call `dev_app()` against the same database (Barrier) → `SELECT count(*) FROM cases` equals the number of findings; a disposition made via the first app survives a third `dev_app()` call.
- [ ] **Step 2: Run** `pytest tests/db/test_source.py tests/api -v` — FAIL.
- [ ] **Step 3: Implement**; update `web/e2e/global-setup.ts` to require `DATABASE_URL` (fail with the Global Constraints message), run `python -m db.reset` against database `audit_e2e` (create it if absent) before starting the API, start uvicorn with `--workers 2`, and pass `DATABASE_URL` to the API; update README run steps (start Postgres, `export DATABASE_URL=postgresql://audit:audit@127.0.0.1:5433/audit`).
- [ ] **Step 4: Run** `pytest -q` PASS; `cd web && DATABASE_URL=postgresql://audit:audit@127.0.0.1:5433/audit_e2e npm run e2e` → all specs PASS against two API workers.
- [ ] **Step 5: Commit** `feat(db): source data in Postgres; dev app and e2e on Postgres with two workers`.

---

### Task 5: Audit "Changes" filter in API and audit page

**Files:**
- Modify: `api/main.py` (`read_audit`), `web/lib/api.ts` (`getAudit`), `web/app/(app)/audit/page.tsx`, `tests/api/test_workbench_api.py`, `web/lib/api.test.ts`, `web/e2e/workbench.spec.ts`
- Create: `web/components/audit/kind-filter.tsx`

**Interfaces:**
- Consumes: `AuditLog.read(..., kind=)` (Task 2).
- Produces: `GET /audit?kind=all|changes|denied|agent` — default `all` (keeps today's behaviour for existing callers); an unknown value → 422 via FastAPI validation (`Literal`). Response shape unchanged. `getAudit(before?: number, kind: AuditKind = "changes")` with `export type AuditKind = "all" | "changes" | "denied" | "agent"`.
- UI: segmented control above the table with options in this order and exact labels: `Changes` · `Denied` · `Agent` · `All`; default `Changes`; selection lives in the `kind` search param; "Older" pagination keeps `kind`. Empty state text: `No records of this kind yet.`

- [ ] **Step 1: Write failing tests**:
  - pytest `test_audit_kind_filter` — after a 200 disposition, a 403 disposition attempt and a `read_me`: `?kind=changes` returns only the disposition; `?kind=denied` only the 403; no `kind` returns all records (existing pagination test unchanged); `?kind=bogus` → 422.
  - vitest `getAudit builds kind and before query` — `getAudit(10, "denied")` requests `/audit?limit=50&kind=denied&before=10`; `getAudit()` requests `/audit?limit=50&kind=changes`.
  - e2e (supervisor): dispose a case, open `/audit` → the disposition row is visible and no `read_case` row is; click `All` → a `read_case` row appears and the URL has `kind=all`.
- [ ] **Step 2: Run** the three — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `pytest -q`, `cd web && npm run lint && npm test && npm run build`, `npm run e2e` — all PASS.
- [ ] **Step 5: Commit** `feat(audit): Changes/Denied/Agent/All filter, default Changes`.

---

### Task 6: Job queue and worker pool

**Files:**
- Create: `db/migrations/0003_jobs.sql`, `agents/__init__.py`, `agents/queue.py`, `agents/worker.py`, `tests/agents/test_queue.py`, `tests/agents/test_worker.py`
- Modify: `pyproject.toml` (`include` adds `agents*`)

**Interfaces:**
- Schema `0003`: `jobs(id bigserial pk, kind text not null, case_id text null, payload jsonb not null default '{}', status text not null check (status in ('queued','running','succeeded','failed','cancelled')), attempts int not null default 0, max_attempts int not null default 3, run_after timestamptz not null default now(), lease_until timestamptz, last_error text, created_at, updated_at)`; partial unique index on `(kind, case_id) WHERE status IN ('queued','running') AND case_id IS NOT NULL`; index on `(status, run_after)`.
- Produces (`agents.queue`):
  - `class ActiveJobExists(Exception)`; `@dataclass Job(id: int, kind: str, case_id: str | None, payload: dict, attempts: int)`
  - `enqueue(pool, kind: str, payload: dict, *, case_id: str | None = None) -> int` (raises `ActiveJobExists` on the partial unique index)
  - `claim(pool, *, lease_seconds: int = 60) -> Job | None` — one transaction: pick the oldest row with (`status='queued'` and `run_after <= now()`) or (`status='running'` and `lease_until < now()`), `FOR UPDATE SKIP LOCKED LIMIT 1`; set `running`, `attempts += 1`, `lease_until = now() + lease`.
  - `heartbeat(pool, job_id: int, *, lease_seconds: int = 60) -> None`
  - `complete(pool, job_id: int) -> None` → `succeeded`
  - `fail(pool, job_id: int, error: str) -> None` → if `attempts >= max_attempts`: `failed`; else `queued` with `run_after = now() + backoff(attempts)`, where `backoff(n) = timedelta(seconds=30 * 2 ** (n - 1))` (30 s, 60 s).
  - (`agents.worker`) `HANDLERS: dict[str, Callable[[Job], None]]` containing `"noop"`; `run_worker(pool, *, concurrency: int, stop: threading.Event, poll_seconds: float = 1.0) -> None` — `concurrency` threads each loop claim → handler → complete/fail, with a heartbeat every `lease_seconds / 3` while a handler runs; unknown kind → `fail(..., "unknown job kind")`. CLI `python -m agents.worker --url URL` reads `AGENT_WORKERS` (default `4`).
- Spend controls (§4.4 token budgets) are **not** in this plan: they need model usage and land with the gateway in Plan B.

- [ ] **Step 1: Write failing tests** (`clean_db`; time controlled by updating `run_after`/`lease_until` directly in SQL, no sleeps longer than 1 s):
  - `test_enqueue_and_claim_fifo`, `test_one_active_job_per_case` (second enqueue for same kind+case raises `ActiveJobExists`; after `complete`, enqueue succeeds).
  - `test_claim_is_exclusive_under_concurrency` — enqueue 20; 8 threads with separate pools claim until `None` → 20 distinct ids, no id twice.
  - `test_expired_lease_is_reclaimed` — claim, set `lease_until = now() - interval '1 second'`, claim again → same id, `attempts == 2`.
  - `test_backoff_schedule` — `fail` after attempt 1 → `run_after ≈ now()+30s` (±5 s); after attempt 2 → `+60s`.
  - `test_third_failure_is_final` — three claim/fail cycles (resetting `run_after` between) → `status == 'failed'`, `last_error` set, next `claim` returns `None`.
  - worker: `test_worker_runs_noop_jobs` (enqueue 5 noop, run worker with concurrency 2 until all `succeeded`, then `stop.set()`; joins within 5 s); `test_handler_exception_marks_retry` (register a raising handler under a test kind via monkeypatch → job back to `queued`, `attempts == 1`, `last_error` contains the exception message).
- [ ] **Step 2: Run** `pytest tests/agents -v` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `pytest -q` PASS, `ruff check .` clean.
- [ ] **Step 5: Commit** `feat(agents): Postgres job queue with leases, backoff and worker pool`.

---

### Task 7: Bicep module for Azure Database for PostgreSQL Flexible Server

**Files:**
- Create: `infra/modules/postgres.bicep`
- Modify: `infra/main.bicep`, `infra/main.parameters.json`, `infra/README.md`

**Interfaces:**
- Consumes: the existing network module's private-endpoint subnet and private DNS pattern, the Key Vault module, and the monitor module's Log Analytics workspace (read `infra/main.bicep` and `infra/modules/*.bicep` for their outputs).
- Produces: module `postgres` — Flexible Server version `17`, `publicNetworkAccess: 'Disabled'`, private endpoint + private DNS zone `privatelink.postgres.database.usgovcloudapi.net`, Entra-only authentication (password auth disabled), geo-redundant backup enabled, diagnostic settings to Log Analytics, a database named `audit`, and a CMK hook (`customerManagedKeyId` parameter, default empty). SKU and storage are parameters with defaults `Standard_D2ds_v5` / `128` GB. No secrets in parameters.

- [ ] **Step 1:** Run `az bicep build --file infra/main.bicep --stdout > /dev/null && az bicep lint --file infra/main.bicep` on main — record that it passes (baseline). (Local `az bicep` only; no login, no deployment.)
- [ ] **Step 2: Implement** the module and wire it in.
- [ ] **Step 3: Run** the same build + lint — PASS with no new warnings.
- [ ] **Step 4: Commit** `feat(infra): Postgres Flexible Server module (private, Entra-only)`.

---

### Task 8: 300-user load test

**Files:**
- Create: `loadtest/__init__.py`, `loadtest/locustfile.py`, `loadtest/check.py`, `loadtest/README.md`, `docs/loadtest/` (results file written in Step 5)
- Modify: `pyproject.toml` (optional extra `loadtest = ["locust==<newest>"]`), `scripts/dev_tokens.py` (add `--users N`), `scripts/synth.py` (add `--payments N`, default `5000`), `tests/scripts/test_dev_tokens.py`, `tests/scripts/test_synth.py`

**Interfaces:**
- Produces:
  - `scripts.dev_tokens.make_users(n: int) -> dict[str, dict]` — `n == 4` (default) returns today's `DEV_USERS` unchanged; otherwise `round(0.8n)` auditors `auditor-001…`, `round(0.13n)` supervisors `supervisor-001…`, and the rest oversight `oversight-001…` (for 300: 240 / 39 / 21). Display names deterministic.
  - `python -m loadtest.check --url URL --requests-file FILE` — exits 0 only if `AuditLog.verify()` passes, `seq` is gap-free from 1, and the audit row count equals the `audited_requests` total that the locustfile writes to `FILE` at test stop; prints a one-line summary.
  - Locust scenario (`locustfile.py`): users pick a token by role from `tokens.json`/`users.json` (`LOADTEST_DEV_DIR`); task weights: reads 80 (`/cases` 25, `/cases/{id}` 25, `/cases/{id}/evidence` 15, `/stats` 10, `/audit?kind=changes` 5 — supervisors/oversight only), writes 15 (notes 8, dispositions 5, reassignments 2 — supervisors only for reassign), think time 1–3 s. Case ids come from each user's own `/cases` response. A 409 on disposition counts as success (expected contention); every other non-2xx is a failure.
- The spec's 5% dossier requests are deferred to Plan B (no dossier endpoint exists yet); recorded as a ruling.

- [ ] **Step 1: Write failing tests**: `test_make_users_default_is_dev_users`, `test_make_users_300_split` (counts 240/39/21, unique ids, roles correct), `test_synth_payments_flag` (`generate(n_payments=20000)` has ≥ 20000 payment rows).
- [ ] **Step 2: Run** — FAIL; **Step 3: Implement**; **Step 4: Run** `pytest -q` PASS.
- [ ] **Step 5: Run the load test** (local, documented in `loadtest/README.md`): fresh `audit_load` database; synth `--payments 20000`; detection run; `dev_tokens --users 300`; API `uvicorn ... --workers 4`; `locust -f loadtest/locustfile.py --headless -u 300 -r 30 -t 10m --host http://127.0.0.1:8000 --csv out/loadtest/run`; then `python -m loadtest.check`. Write `docs/loadtest/2026-12-25-foundation.md` with: machine spec, case count, request mix, p50/p95/p99 per endpoint, error count, check output. **Pass:** p95 < 500 ms reads, < 1 s writes, zero 5xx, check exits 0. If a threshold is missed, record the numbers, profile the top offender, fix it in this task, and re-run (the result file shows the final run and notes earlier ones).
- [ ] **Step 6: Commit** `test(load): 300-user Locust scenario, audit integrity check and results`.

---

## Self-review notes

- Spec §4.2 → Tasks 1, 3, 4; §4.3 → Tasks 2, 5; §4.4 queue → Task 6 (spend controls → Plan B, ruled); §4.5 → Task 8 (dossier mix → Plan B, ruled); §4.6 → Task 7; §7 item 1 CI Postgres → Task 1, e2e on Postgres + multi-worker → Task 4.
- Names used across tasks: `make_pool`, `migrate`, `bound`/`current_connection`, `AuditLog(pool)`, `audit_kind`, `CHANGE_ACTIONS`, `CaseStore(pool).seed`, `CaseStore.from_findings(pool, …)`, `load_inputs_to_db`, `read_inputs`, `EvidenceIndex.from_db`, `enqueue/claim/heartbeat/complete/fail`, `run_worker`, `make_users`.
