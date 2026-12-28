# Phase 3A Plan A: Pilot-Grade Foundation — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Close the eight Phase-2-deferred items, the pre-pilot security requirements that don't depend on Azure or contracts, and QA's traceability requirements, so every later flag is re-performable and every model or tool call is accounted for.

**Architecture:** Changes stay inside the existing modules: Postgres migrations (`db/migrations/0011`–`0016`), the model gateway and agent loop, the run-token module, the MCP wrapper, the case store and API, and the Next.js workbench. A new `prod_app()` factory sits beside `dev_app()`. The web app gains Entra ID sign-in alongside the dev-token path. Plan B (hosted hub-and-spoke environment) and Plan C (contracts and pilot kit) follow and consume what this plan produces.

**Tech Stack:** Python 3.12, FastAPI, psycopg 3, LangGraph, PyJWT, `cryptography` (ES256), `azure-keyvault-keys` + `azure-identity` (signer only), Postgres 17, Next.js 16 / React 19, Auth.js v5 (`next-auth@5`, Microsoft Entra ID provider), Vitest, Playwright, GitHub Actions.

**Spec:** `docs/superpowers/specs/2026-12-27-phase-3a-foundation-and-contracts-design.md` (sections 5.1–5.3, 5.2 items S1–S4, S6, S8, S9, and section 11). Items S5, S7, 5.4 and 5.5 belong to Plans B and C.

## Global Constraints

- Branch `feat/phase-3a` from `main` at `13476b5`. Never stage repo-root `package.json`, `package-lock.json`, `.mcp.json`, `.playwright-mcp/` or `.vscode/`.
- Tests: `DATABASE_URL=postgresql://audit:audit@127.0.0.1:5433/audit_test .venv/bin/python -m pytest -q -p no:cacheprovider`; lint `.venv/bin/ruff check .`; web `cd web && npm run lint && npm test`.
- No test or CI step calls a real model or a real Azure service. Key Vault and Entra are faked in tests.
- Synthetic data only. Never read `.env`; never print keys or tokens; tokens and headers are never logged or audited.
- Flag and explain, never allege. AI-drafted text is labelled "AI-drafted, verify before relying" wherever it appears, including exports.
- Every state change writes its audit record in the same transaction as the change. Every model and tool attempt, success or failure, leaves exactly one `agent_steps` row and one audit record.
- The model, agents and MCP servers hold no write or DDL privilege on any table.
- Roles (Entra app role values, exact): `auditor`, `supervisor`, `qa`, `data_steward`, `admin`, `oversight`.
- Referral: two distinct supervisors, neither the confirming auditor nor anyone who recorded a claim verification on the case; every review note resolved first.
- Run-token TTL: default 900 s, configurable, hard max 3600 s; signing ES256.
- Reason text: 1–2000 characters after trimming for the check (stored exactly as entered); reject NUL and C0/C1 control characters other than `\n` and `\t`, bidi controls U+202A–U+202E and U+2066–U+2069, and zero-width U+200B–U+200D, U+2060, U+FEFF.
- `prod_app()` refuses `APP_ENV=dev`, any `DEV_*` variable, pending migrations, a missing `WEB_ORIGIN`, and any token without `mfa` in `amr`.
- Commit trailers: `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` and `Claude-Session: https://claude.ai/code/session_01Q3iUdLCDgByB4tP29vuCZW`.

## Review Focus

1. **A model call that raises after tokens were spent** (provider timeout mid-stream): one `agent_steps` row with outcome `timeout`, one audit record, and the run's error recorded. No double count, no missing row. Test owned by Task 3.
2. **A token for a run that finished while a tool call is in flight**: the next tool call is refused with `unauthorized: run finished`, and the refusal is itself recorded. Test owned by Task 5.
3. **Two supervisors approving the same referral at the same moment**: exactly one becomes the first approval and the other the second, or the second is refused if it's the same person. Never two "first" approvals. Test owned by Task 10.
4. **An auditor's workpaper edit containing the AI label text removed**: the export still labels every AI-drafted section, because the label comes from provenance, not from the text. Test owned by Task 11.
5. **A reason that looks empty but isn't** (only zero-width or bidi characters, or only whitespace): refused with 422, not stored. Test owned by Task 4.

---

## File map

| Area | Files |
|---|---|
| Settings | Create `common/__init__.py`, `common/settings.py` |
| Migrations | Create `db/migrations/0011_verify_interval.sql`, `0012_db_roles.sql`, `0013_agent_attempts.sql`, `0014_runtime_settings.sql`, `0015_traceability.sql`, `0016_review.sql` |
| DB roles | Create `scripts/provision_db_roles.py`; modify `mcp_servers/common.py`, `mcp_servers/scope.py` |
| Gateway / loop | Modify `agents/gateway.py`, `agents/agent_loop.py`, `agents/dossier_job.py`; create `agents/kill_switch.py` |
| Run tokens | Modify `agents/run_token.py`, `agents/tools.py`, `mcp_servers/common.py`; create `docs/runbooks/run-token-rotation.md` |
| Case API | Modify `api/main.py`, `api/cases.py`, `api/auth.py`, `api/audit.py`; create `api/text.py`, `api/review.py`, `api/export.py`, `api/settings_api.py` |
| Detection | Modify `detection/models.py`, `detection/run.py`, `detection/rules/*.py`, `db/source.py`, `scripts/synth.py` |
| Agents provenance | Modify `agents/pipeline.py`, `api/dossier.py` |
| Prod app | Modify `api/main.py` (`prod_app`), `agents/worker.py` |
| Web | Modify `web/lib/session.ts`, `web/lib/api.ts`, `web/components/case/dossier-panel.tsx`, `web/components/case/action-bar.tsx`; create `web/auth.ts`, `web/app/api/auth/[...nextauth]/route.ts`, `web/components/case/verify-claim.tsx`, `web/components/case/workpaper-editor.tsx`, `web/components/case/review-notes.tsx`, `web/components/case/independence-dialog.tsx`, `web/e2e/hostile-labels.spec.ts` |
| CI / attestation / docs | Modify `.github/workflows/ci.yml`; create `scripts/attest_synthetic.py`, `docs/entra-app-registration.md`, `docs/system-boundary.md`; modify `docs/threat-model.md`, `db/documents.py` |

---

### Task 1: One verification-staleness setting (A5)

**Files:**
- Create: `common/__init__.py`, `common/settings.py`, `db/migrations/0011_verify_interval.sql`
- Modify: `api/audit.py:129-131,313-345`, `api/main.py:185`, `agents/worker.py:136`
- Test: `tests/test_settings.py`, `tests/api/test_audit.py`

**Interfaces:**
- Produces: `common.settings.audit_verify_seconds() -> float` (reads `AUDIT_FULL_VERIFY_SECONDS`; unset, empty, non-numeric or ≤ 0 raises `SettingMissing`); `common.settings.SettingMissing(RuntimeError)`. `audit_verify_status` gains `interval_seconds double precision` (nullable for old rows).

- [ ] **Step 1: Write failing tests**

```python
# tests/test_settings.py
@pytest.mark.parametrize("value", [None, "", "0", "-5", "abc"])
def test_audit_verify_seconds_missing(monkeypatch, value):
    if value is None: monkeypatch.delenv("AUDIT_FULL_VERIFY_SECONDS", raising=False)
    else: monkeypatch.setenv("AUDIT_FULL_VERIFY_SECONDS", value)
    with pytest.raises(SettingMissing): audit_verify_seconds()

def test_audit_verify_seconds(monkeypatch):
    monkeypatch.setenv("AUDIT_FULL_VERIFY_SECONDS", "120")
    assert audit_verify_seconds() == 120.0

# tests/api/test_audit.py
def test_status_unverified_when_worker_interval_differs(clean_db, pg_pool, monkeypatch):
    log = AuditLog(pg_pool); log.append("u", "read", "cases", {"outcome": 200})
    monkeypatch.setenv("AUDIT_FULL_VERIFY_SECONDS", "300"); log.verify(force_full=True)  # stores interval 300
    monkeypatch.setenv("AUDIT_FULL_VERIFY_SECONDS", "60")
    assert log.status() == (False, "verifier interval differs from this process")

def test_status_unverified_when_setting_missing(clean_db, pg_pool, monkeypatch):
    monkeypatch.delenv("AUDIT_FULL_VERIFY_SECONDS", raising=False)
    assert AuditLog(pg_pool).status() == (False, "AUDIT_FULL_VERIFY_SECONDS is not set")
```

(Use the existing `verify` / `status` signatures in `api/audit.py`; if `verify` names its forcing flag differently, use that name.)

- [ ] **Step 2: Run, expect FAIL** (`ModuleNotFoundError: common`).
- [ ] **Step 3: Implement.** Migration adds the column. `AuditLog` writes `interval_seconds` with every status row and `status()` returns the two messages above; the staleness window stays `3 × interval`. `create_app` and `agents/worker.main` both call `audit_verify_seconds()`. The API keeps its in-process scan off unless `full_verify_seconds` is passed. Remove `_verify_interval`. The dev path keeps working: `dev_app` sets nothing, and `status()` reports the missing setting as unverified instead of skipping.
- [ ] **Step 4: Run the two test files, expect PASS; run the full suite.**
- [ ] **Step 5: Commit** `feat(audit): one shared verification-interval setting (A5)`.

### Task 2: Least-privilege database roles (A1, A4 migration role)

**Files:**
- Create: `db/migrations/0012_db_roles.sql`, `scripts/provision_db_roles.py`
- Modify: `mcp_servers/common.py:98-112`, `mcp_servers/scope.py:46-80`
- Test: `tests/db/test_roles.py`, `tests/mcp_servers/test_scope.py`

**Interfaces:**
- Produces: NOLOGIN group roles `mcp_reader` and `app_runtime`. `mcp_reader`: `SELECT` on every `src_*` table, `documents`, `document_pages`, column-level `SELECT (case_id, finding)` on `cases`, and `SELECT (run_id, finished_at)` on `agent_runs` (column added in Task 3's migration, so put this grant in `0013`). `app_runtime`: `SELECT, INSERT, UPDATE, DELETE` on app tables, except `audit_log` (`SELECT, INSERT` only) and `schema_migrations` (`SELECT`); `USAGE` on sequences; no DDL. `ALTER DEFAULT PRIVILEGES` so later migrations' tables are covered (each later migration in this plan also states its own grants explicitly).
- `scripts/provision_db_roles.py --login <name> --member-of <group> [--password-env VAR | --entra-principal <object-id>]`: creates or updates a LOGIN role, grants membership, and sets `default_transaction_read_only = on` on it when the group is `mcp_reader` (role settings don't inherit from groups). Never prints the password.
- `mcp_servers.common.run_main` appends `options=-c default_transaction_read_only=on` to the DSN; reads `MCP_DATABASE_URL` (not `DATABASE_URL`) and refuses to start without it.
- `mcp_servers.scope.load_scope` reads `cases.finding` directly (one `SELECT finding FROM cases WHERE case_id = %s`) instead of `CaseStore.get`.

- [ ] **Step 1: Failing tests.** `tests/db/test_roles.py` provisions a throwaway login `mcp_test_<random>` in `mcp_reader` with a random password, connects as it, and asserts each statement raises `psycopg.errors.InsufficientPrivilege` or `ReadOnlySqlTransaction`: `INSERT INTO src_vendors ...`, `UPDATE documents SET ...`, `DELETE FROM document_pages`, `SELECT * FROM audit_log`, `SELECT state FROM cases`, `CREATE TABLE x (a int)`. It asserts `SELECT count(*) FROM src_payments` and `SELECT finding FROM cases` succeed. A second test does the same for an `app_runtime` login: `UPDATE audit_log` and `DELETE FROM audit_log` refused, `CREATE TABLE` refused, `INSERT INTO case_notes` allowed. Drop the logins in teardown. `tests/mcp_servers/test_scope.py` gains a test that `load_scope` runs on a connection pool logged in as the `mcp_reader` login.
- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement** the migration (idempotent `DO $$ ... IF NOT EXISTS (SELECT FROM pg_roles ...)` blocks), the script and the two module changes. Update every MCP test fixture and `docker-compose.yml` dev wiring to pass `MCP_DATABASE_URL`.
- [ ] **Step 4: Run `tests/db tests/mcp_servers`, then the full suite; expect PASS.**
- [ ] **Step 5: Commit** `feat(db): read-only MCP role and no-DDL runtime role (A1)`.

### Task 3: Every model and tool attempt is recorded (A2)

**Files:**
- Create: `db/migrations/0013_agent_attempts.sql`
- Modify: `agents/gateway.py:86-178`, `agents/agent_loop.py:91-100`, `agents/dossier_job.py:34-92`
- Test: `tests/agents/test_gateway.py`, `tests/agents/test_pipeline.py`

**Interfaces:**
- Produces: `agents.gateway.Outcome` (`StrEnum`): `ok`, `refusal`, `provider_error`, `timeout`, `budget_denied`, `daily_cap_denied`, `kill_switch`, `unknown_tool`, `tool_exception`, `tool_error`. Audit `detail` keeps `outcome` as an HTTP-like status (200 ok and tool success; `"refusal"` unchanged; 502 provider_error; 504 timeout; 429 budget/daily cap; 503 kill switch; 404 unknown_tool; 500 tool_exception; the tool's own status for tool_error) and adds `attempt: <Outcome>`; for failures also `error_class` (exception class name) and `http_status` when the provider exception carries one. Never the message text.
- Migration: `agent_steps.response` already nullable; add `agent_steps.error_class text`; `agent_runs.finished_at timestamptz` (set by `_store` and `record_failure`); grant `SELECT (run_id, finished_at) ON agent_runs TO mcp_reader`.
- `Gateway.call` writes the failure row and audit record in its own pooled connection (its own transaction) before re-raising, so a caller's rollback cannot remove it. Denials (`BudgetExceeded`, `DailyCapReached`) write an `agent_steps` row with `kind='model'`, `outcome` the enum value, and no request body beyond `{"role", "model"}`.
- `agent_loop.run_agent` catches any exception from `tools.call`, records it as `{"error": "tool_exception", "detail": <class name>}` with outcome 500, and continues the loop with an `is_error` tool result. Unknown tools are recorded with `attempt=unknown_tool`.
- Timeout classification: `httpx.TimeoutException`, `TimeoutError`, and the provider SDK's timeout error classes (`anthropic.APITimeoutError`) map to `timeout`; other exceptions map to `provider_error`.

- [ ] **Step 1: Failing tests** in `tests/agents/test_gateway.py`, one per outcome, using a fake provider that raises or returns. Each asserts exactly one new `agent_steps` row with the expected `outcome` and `error_class`, exactly one audit record with the expected `attempt` and `outcome`, and that the record survives when the caller's transaction rolls back (call inside `with pool.connection() as c:` that then raises). Include `test_timeout_after_partial_usage_is_one_row` (Review Focus 1). Pipeline test: a tool client whose `call` raises `RuntimeError` produces a 500 tool row and the run continues to a dossier.
- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run `tests/agents`, then the full suite.**
- [ ] **Step 5: Commit** `feat(agents): audit every model and tool attempt, including failures (A2)`.

### Task 4: Reason and free-text validation (A6)

**Files:**
- Create: `api/text.py`
- Modify: `api/main.py:82-101,434-455`
- Test: `tests/api/test_text.py`, `tests/api/test_cases_api.py`

**Interfaces:**
- `api.text.validate_reason(value: str, *, max_len: int = 2000) -> str` raises `ValueError` with a generic message for the rules in Global Constraints, returns `value` unchanged. Used as the field validator on `DispositionBody.reason`, `NoteBody.text`, the new `ReferralBody.reason` (referral now requires a reason), the kill-switch reason, and every text body added in Tasks 6 and 9–10.
- Stored exactly as entered and hashed into the chain: the audit detail for a disposition carries `reason_sha256` of the stored text.

- [ ] **Step 1: Failing tests**, parametrized: `""`, `"   "`, `"\u200b\u200b"`, `"\u202eabc"` with only bidi characters left after stripping (Review Focus 5), `"a\x00b"`, `"a\x07b"`, `"\x85"`, 2001 chars → 422; `"line1\nline2\tx"`, 2000 chars, `"naïve café"`, Arabic and CJK text → accepted and read back byte-for-byte equal; the referral endpoint without a reason → 422.
- [ ] **Step 2–4: Run fail, implement, run pass, full suite.**
- [ ] **Step 5: Commit** `feat(api): strict reason validation, stored exactly as entered (A6)`.

### Task 5: Asymmetric, scoped, revocable run tokens (A3)

**Files:**
- Modify: `agents/run_token.py`, `agents/tools.py:92-110,134-160`, `agents/agent_loop.py`, `mcp_servers/common.py:39-75`, `pyproject.toml`
- Create: `docs/runbooks/run-token-rotation.md`
- Test: `tests/agents/test_run_token.py` (replace), `tests/mcp_servers/test_http.py`

**Interfaces:**
- Token: compact JWS, header `{"alg":"ES256","typ":"run+jwt","kid":<key id>}`, claims `{case_id, run_id, role, tools: [sorted tool names], jti: uuid4 hex, iat, exp}`. Verify with PyJWT `algorithms=["ES256"]` only, requiring all claims.
- `agents.run_token.TokenSigner` protocol: `kid: str`, `sign(signing_input: bytes) -> bytes` (raw 64-byte r‖s). `LocalEcSigner(private_pem: bytes, kid: str)`; `KeyVaultSigner(key_id: str, credential)` using `azure.keyvault.keys.crypto.CryptographyClient.sign(SignatureAlgorithm.es256, sha256(signing_input))`.
- `mint(case_id, run_id, role, tools, *, signer, ttl_seconds=None, now=None) -> str`; `ttl_seconds` defaults to `run_token_ttl()`.
- `run_token_ttl() -> int` reads `MCP_RUN_TOKEN_TTL_SECONDS` (default 900; > 3600 or ≤ 0 raises `ValueError`).
- `verify(token, *, public_keys: Mapping[str, EllipticCurvePublicKey], now=None) -> RunScope`, where `RunScope` gains `role: str`, `tools: frozenset[str]`, `jti: str`. Unknown `kid` raises `InvalidRunToken("unknown key")`. Two keys at once allows rotation.
- `signer_from_env()`: `MCP_RUN_TOKEN_KEY_VAULT_KEY_ID` set → `KeyVaultSigner` with `DefaultAzureCredential`; otherwise `MCP_RUN_TOKEN_SIGNING_KEY` (PEM) → `LocalEcSigner`; neither → `RuntimeError`. `public_keys_from_env()` reads `MCP_RUN_TOKEN_PUBLIC_KEYS` (JSON `{kid: pem}`). Tool servers never receive a private key. Remove `MCP_RUN_TOKEN_SECRET` everywhere.
- `ToolClient` gains `for_role(role: str) -> ToolClient`. `HttpToolClient(urls, mint_for_role: Callable[[str], str])`; `for_role` mints a token whose `tools` are `ROLE_TOOLS[role]`. `run_agent` calls `tools.for_role(role)` once per agent step. `InProcessToolClient.for_role` returns itself.
- MCP wrapper: after verifying, refuse with `unauthorized: tool not allowed` if the tool isn't in `scope.tools`, and with `unauthorized: run finished` if `agent_runs.finished_at` is set for `run_id` (read under `mcp_reader`).
- `scripts/dev_tokens.py` (or a new `scripts/run_token_keys.py`) generates a local P-256 key pair for dev and CI.

- [ ] **Step 1: Failing tests**: expired, wrong case, finished run (Review Focus 2), wrong role or tool, tampered payload, `alg: none`, HS256 with the public key as secret, unknown `kid`, rotation with two keys, TTL config bounds, `KeyVaultSigner` against a fake `CryptographyClient` producing a signature that `verify` accepts.
- [ ] **Step 2–4: Run fail, implement, run pass, full suite.**
- [ ] **Step 5: Write the runbook** (generate new key or Key Vault key version, add its public key under a new `kid`, switch the signer, remove the old key after max TTL, record each step in the change log).
- [ ] **Step 6: Commit** `feat(agents): ES256 run tokens scoped to role and tools, revoked at run end (A3)`.

### Task 6: Model kill switch (S4)

**Files:**
- Create: `db/migrations/0014_runtime_settings.sql`, `agents/kill_switch.py`, `api/settings_api.py`
- Modify: `agents/gateway.py`, `api/main.py`
- Test: `tests/agents/test_kill_switch.py`, `tests/api/test_settings_api.py`

**Interfaces:**
- Table `runtime_settings (key text PRIMARY KEY, value jsonb NOT NULL, updated_by text NOT NULL, updated_at timestamptz NOT NULL)`, grants to `app_runtime`. Key `model_calls_enabled`, value `{"enabled": bool, "reason": str}`. A missing row means enabled.
- `agents.kill_switch.model_calls_enabled(pool) -> tuple[bool, str | None]`; `set_model_calls(pool, audit, *, enabled: bool, actor: str, reason: str) -> None` (writes the row and the audit record `model_kill_switch` in one transaction; reason validated with Task 4's `validate_reason`).
- `Gateway.call` checks `model_calls_enabled` on every call before the budget checks; when disabled it raises `ModelCallsDisabled` after recording the `kill_switch` attempt (Task 3). `dossier_job.TERMINAL` gains `(ModelCallsDisabled, "model calls are disabled")`.
- `POST /admin/model-calls` body `{"enabled": bool, "reason": str}`, `admin` role only (others 403), audited. `GET /admin/model-calls` for `admin` and `supervisor`.
- CLI: `python -m agents.kill_switch off --reason "..."` / `on --reason "..."`, actor `system:operator`.

- [ ] **Step 1: Failing tests**: disabled switch blocks the next call with one `kill_switch` row; re-enabled switch lets calls through; a run in progress fails cleanly with "model calls are disabled"; API role matrix (admin 200, supervisor 403 on POST, auditor 403); audit record written.
- [ ] **Step 2–4: Run fail, implement, run pass, full suite.**
- [ ] **Step 5: Commit** `feat(agents): model kill switch, changeable without a redeploy (S4)`.

### Task 7: Shorter `audit_head` lock hold (A8)

**Files:**
- Modify: `api/cases.py:233-251`, `db/tx.py` (if the timeouts live there)
- Test: `tests/api/test_authz_race.py`, `tests/api/test_cases_api.py`

**Interfaces:**
- `CaseStore._mutate` order becomes: `SET LOCAL lock_timeout = '5s'`, `SET LOCAL statement_timeout = '15s'`, lock case, authorize, validate, apply, audit (joined; takes `audit_head` last), reload, commit. A failure anywhere still rolls everything back.

- [ ] **Step 1: Failing tests**: (a) an audit write that raises after `apply` leaves no case change and no audit row; (b) while transaction A holds the case lock on case X, a mutation of case Y commits without waiting for A (measure with two threads; assert Y finishes before A releases); (c) a lock wait longer than 5 s fails with 500 and changes nothing.
- [ ] **Step 2–4: Run fail, implement, run pass, full suite.**
- [ ] **Step 5: Re-run the load test** exactly as `docs/loadtest/2026-12-25-foundation.md` "Final run" describes (300 users, 10 min) against `audit_eval`, and append a "Phase 3A A8 re-run" section with p50/p95/p99 and error rate. Expected: p95 at or below the recorded Phase 2 figure. If it's worse, report it; don't tune further here.
- [ ] **Step 6: Commit** `perf(cases): take the audit head lock last, add lock and statement timeouts (A8)`.

### Task 8: Data extracts, rule parameters and agent versions (T1–T3)

**Files:**
- Create: `db/migrations/0015_traceability.sql`
- Modify: `db/source.py`, `scripts/synth.py`, `detection/models.py`, `detection/run.py`, `detection/rules/*.py`, `api/cases.py` (`finding_to_json`, `finding_from_json`, `seed`), `agents/pipeline.py`, `api/dossier.py`, `api/main.py` (`case_json`, dossier endpoints)
- Test: `tests/db/test_source.py`, `tests/detection/test_run.py`, `tests/agents/test_pipeline.py`, `tests/api/test_cases_api.py`

**Interfaces:**
- Table `data_extracts (extract_id uuid PRIMARY KEY, source text NOT NULL, as_of date NOT NULL, row_counts jsonb NOT NULL, control_totals jsonb NOT NULL, input_sha256 jsonb NOT NULL, tie_out jsonb NOT NULL, loaded_by text NOT NULL, loaded_at timestamptz NOT NULL)`; `cases.extract_id uuid REFERENCES data_extracts`. Grants: `app_runtime` all DML; `mcp_reader` none.
- `scripts/synth.py` writes `control_totals.json` beside the CSVs: per table `{"rows": int, "amount_total": "decimal string" | null}` (amount columns: `src_payments.amount`).
- `db.source.load_inputs_to_db(pool, input_dir, manifest, *, source: str, as_of: date, loaded_by: str) -> UUID` refuses with `InputMismatch("control totals do not tie out: ...")` when loaded rows or sums differ from `control_totals.json`, else writes the extract row, audits `data_extract_loaded` with the extract id and hashes, and returns the id.
- `Finding` gains `parameters: Mapping[str, str]` (`field(default_factory=dict, compare=False, hash=False)`); excluded from `finding_id`. Every rule sets it, e.g. SPLIT_PO `{"threshold": "5000.00", "window_days": "<its value>", "threshold_source": "configured default (synthetic)"}`. `findings.json` and `cases.finding` carry it.
- `agents.pipeline.GRAPH_VERSION = "3a.1"`; `agents.pipeline.provenance() -> dict` returns `{"graph_version", "prompts": {role: sha256 of prompt file}, "models": {role: deployment_name(...)}}`. Migration adds `agent_runs.provenance jsonb`, written when the run is created.
- `GET /cases/{id}` returns `extract` (id, source, as_of, input hashes), `rule_parameters`; `GET /cases/{id}/dossier` returns `provenance`.

- [ ] **Step 1: Failing tests**: tie-out success writes one extract and one audit row; a CSV with one row removed (and its hash re-signed in the manifest) is refused for the tie-out; each rule's findings carry the parameters listed in that rule module; `finding_id` unchanged by parameters; provenance prompt hashes change when a prompt file changes; API returns the three fields.
- [ ] **Step 2–4: Run fail, implement, run pass, full suite.** Regenerate dev data with `scripts.synth` so `control_totals.json` exists.
- [ ] **Step 5: Commit** `feat: data-extract tie-out, rule parameters and agent provenance on every flag (T1-T3)`.

### Task 9: Claim verification and auditor workpaper edits (T4, T5)

**Files:**
- Create: `api/review.py` (store functions for Tasks 9 and 10), part of `db/migrations/0016_review.sql`
- Modify: `api/main.py`
- Test: `tests/api/test_review_api.py`

**Interfaces:**
- Tables: `claim_verifications (id bigserial, run_id uuid REFERENCES agent_runs, case_id text, claim_id text, verifier text, verdict text CHECK (verdict IN ('agree','disagree','could_not_trace')), note text NOT NULL, created_at timestamptz)`; `workpaper_versions (id bigserial, run_id uuid, case_id text, author text, body_md text NOT NULL, created_at timestamptz)`. Append-only (no UPDATE/DELETE grant to `app_runtime`).
- `POST /cases/{id}/dossier/claims/{claim_id}/verification` body `{"verdict", "note"}` (note validated, may be empty only for `agree`). Allowed: assigned `auditor`, `supervisor`, `qa`. Unknown claim id → 404. Audited `claim_verified`.
- `GET /cases/{id}/dossier` adds per claim `verifications: [{verifier, verdict, note, created_at}]` (latest per verifier first).
- `POST /cases/{id}/dossier/workpaper` body `{"body_md"}` (max 100,000 chars, Task 4 rules except length); assigned `auditor` or `supervisor`. `GET /cases/{id}/dossier/workpaper` returns `{ai_draft, current, versions: [...], diff}` where `diff` is `difflib.unified_diff` of AI draft vs current. The AI draft (`dossiers.workpaper_md`) is never modified.

- [ ] **Step 1: Failing tests**: role matrix (unassigned auditor 404, oversight 403, admin 403), each verdict stored and audited, unknown claim 404, versions append and diff correct, the AI draft unchanged after edits.
- [ ] **Step 2–4: Run fail, implement, run pass, full suite.**
- [ ] **Step 5: Commit** `feat(api): per-claim verification and versioned auditor workpaper (T4, T5)`.

### Task 10: QA role, review notes, independence and two-supervisor referral (T6, T7)

**Files:**
- Modify: `api/auth.py:22-28`, `api/main.py` (role sets, endpoints), `api/cases.py` (states, `approve_referral`), `api/review.py`, `db/migrations/0016_review.sql`
- Test: `tests/api/test_review_api.py`, `tests/api/test_cases_api.py`, `tests/api/test_authz_race.py`

**Interfaces:**
- `Role.qa = "qa"`. `READ_ALL_ROLES` adds `qa`; `qa` can't disposition, reassign or approve referrals.
- Tables: `review_notes (id bigserial, case_id text, run_id uuid NULL, author text, body text, created_at, resolution text NULL, resolved_by text NULL, resolved_at NULL)`; `independence_statements (case_id text, user_id text, statement text NOT NULL, parties_checked jsonb NOT NULL, created_at, PRIMARY KEY (case_id, user_id))`; `referral_approvals (case_id text, approver text, created_at, PRIMARY KEY (case_id, approver))`.
- `POST /cases/{id}/review-notes` (`supervisor`, `qa`); `POST /cases/{id}/review-notes/{note_id}/resolution` body `{"resolution"}` (assigned auditor or supervisor; not the note's author). All audited.
- `POST /cases/{id}/independence` body `{"statement", "parties_checked": [str]}`. Required before that user's first disposition, claim verification or workpaper edit on the case (else 409 `{"detail": "Independence statement required"}`). For `VEND_EMP` cases `parties_checked` must be non-empty (422 otherwise).
- New `CaseState.referral_pending_second` between `confirmed` and `referral_approved`. `POST /cases/{id}/referral` by a supervisor: refused (409) if any review note is unresolved; refused (403) if the approver confirmed the case, recorded any claim verification on it, or already approved; the first approval moves to `referral_pending_second`, the second distinct approval to `referral_approved`. Both approvals audited; the row lock on the case serialises concurrent approvals (Review Focus 3).
- Web state labels and filters gain `referral_pending_second` ("Awaiting second sign-off") in Task 12.

- [ ] **Step 1: Failing tests**: QA reads all cases, gets 403 on disposition and referral; independence gate 409 then success; VEND_EMP parties rule; unresolved note blocks referral; the confirmer, a claim verifier and the same supervisor twice are each refused; two distinct supervisors reach `referral_approved`; two threads approving at once give one first and one second approval (or one refusal if same user), never two first approvals.
- [ ] **Step 2–4: Run fail, implement, run pass, full suite.**
- [ ] **Step 5: Commit** `feat(api): QA role, review notes, independence and two-supervisor referral (T6, T7)`.

### Task 11: Workpaper export bundle (T8, T9)

**Files:**
- Create: `api/export.py`
- Modify: `api/main.py`
- Test: `tests/api/test_export.py`

**Interfaces:**
- `GET /cases/{id}/export` (`supervisor`, `qa`, assigned `auditor`) returns `application/zip` named `case-<first 12 of id>-<UTC timestamp>.zip`, audited `case_exported` with the manifest hash. Contents:
  - `workpaper.md` and `workpaper.pdf` (PDF via `scripts/pdf_writer.py`). Sections taken from the AI draft carry the heading suffix ` — AI-drafted, verify before relying`. Sections the auditor wrote or changed carry ` — Auditor-edited` (decided by comparing to the AI draft, not by the text, Review Focus 4). Every unsupported or removed claim is shown with its label and reason.
  - `case.json` (finding, rule parameters, extract, state, history), `verifications.json`, `review_notes.json`, `independence.json`, `evidence_index.json` (each citation: source type, id, page, and the record values shown in the workbench, with masking applied), `provenance.json`.
  - `audit_excerpt.jsonl` (every audit record whose target is the case, in seq order) and `audit_verification.json` (the chain's `status()` and head at export time).
  - `manifest.json` listing every other file with its SHA-256.
- Never includes full bank account numbers, tokens, or prompts and responses.

- [ ] **Step 1: Failing tests**: the bundle lists exactly these files; manifest hashes match; every AI-drafted section labelled even after an edit that deletes the label text; an unsupported claim appears with its label; no 9+ digit unmasked bank number anywhere in the bundle; role matrix; audit record written.
- [ ] **Step 2–4: Run fail, implement, run pass, full suite.**
- [ ] **Step 5: Commit** `feat(api): case workpaper export bundle with manifest and audit excerpt (T8, T9)`.

### Task 12: Workbench: review controls and safe citation labels (A7, T4–T8 UI)

**Files:**
- Create: `web/components/case/verify-claim.tsx`, `workpaper-editor.tsx`, `review-notes.tsx`, `independence-dialog.tsx`, `web/e2e/hostile-labels.spec.ts`
- Modify: `web/lib/api.ts`, `web/lib/format.ts`, `web/components/case/dossier-panel.tsx:18-35`, `web/components/case/action-bar.tsx`, `web/app/actions.ts`
- Test: colocated `*.test.tsx`, `web/e2e/hostile-labels.spec.ts`

**Interfaces:**
- `chipLabel(c: Citation): string` builds labels only from `source_type` (must be one of the known types, else the chip reads "source") and an id matching `^[A-Za-z0-9:_-]{1,64}$` (else "invalid id"), plus `p.<n>` for integer pages. Payment chips read `Payment P000123`, not `payment payment:P000123`. Model text never goes into `href`, `id`, `title` or `data-*` attributes.
- Claim row: verdict buttons (Agree / Disagree / Could not trace) with a note field, and the list of existing verifications.
- Workpaper tab: AI draft (read-only, labelled), the auditor's editor with save, version list, and a diff view.
- Review notes panel with resolve action; independence dialog shown before the first action that requires it (on a 409 from the API); "Export workpaper" in the action bar; second sign-off state shown on the referral control.
- Server actions in `web/app/actions.ts` for each new endpoint, using the existing session pattern.

- [ ] **Step 1: Failing tests**: Vitest for `chipLabel` with hostile inputs (`<img src=x onerror=alert(1)>`, `javascript:alert(1)`, `" onmouseover="x`, 10 kB strings, RTL override); component tests for each new control; Playwright `hostile-labels.spec.ts` renders a dossier fixture with hostile citation fields and asserts no dialog fires, no attribute contains the payload, and the visible chip text is safe.
- [ ] **Step 2–4: Run fail, implement, run pass (`npm run lint && npm test`, `npm run e2e -- hostile-labels`).**
- [ ] **Step 5: Commit** `feat(web): claim verification, workpaper editor, review notes, export, safe chip labels (A7, T4-T8)`.

### Task 13: Production entrypoint with MFA enforcement (A4, S1 API)

**Files:**
- Modify: `api/auth.py`, `api/main.py` (add `prod_app`), `agents/worker.py`
- Test: `tests/api/test_prod_app.py`, `tests/api/test_auth.py`

**Interfaces:**
- `JwtVerifier(..., require_mfa: bool = False)`: when true, a token whose `amr` claim isn't a list containing `"mfa"` raises `AuthError("mfa required")`; the API answers 401 with `WWW-Authenticate: Bearer error="insufficient_claims"` and audits `auth_failed` with `reason: "mfa_required"`.
- `api.main.prod_app() -> FastAPI` (factory for `uvicorn api.main:prod_app --factory`). Required env: `APP_ENV` in `{"pilot", "prod"}`, `DATABASE_URL`, `ENTRA_TENANT_ID`, `ENTRA_API_AUDIENCE`, `WEB_ORIGIN`, `AUDIT_FULL_VERIFY_SECONDS`, `USER_DIRECTORY_JSON`. Issuer `https://login.microsoftonline.com/{tenant}/v2.0`; JWKS `https://login.microsoftonline.com/{tenant}/discovery/v2.0/keys`; `require_mfa=True`. Refuses (raises `RuntimeError` naming the problem) on: any `DEV_*` variable, `APP_ENV=dev`, missing variables, pending migrations (compare `schema_migrations` with `db/migrations`), or no `data_extracts` row. Never migrates, never seeds, never loads files.
- `agents.worker.main` refuses `APP_ENV` other than `dev`, `pilot`, `prod`, and in `pilot`/`prod` refuses any `DEV_*` variable or a `MCP_RUN_TOKEN_SIGNING_KEY` (Key Vault signer required).

- [ ] **Step 1: Failing tests**: a startup matrix, one case per refusal above, each asserting the message; a happy path with a fake JWKS (monkeypatch `PyJWKClient`) where an MFA token gets 200 and a password-only token gets 401 with the header and audit record; `prod_app` performs no writes on startup (row counts unchanged).
- [ ] **Step 2–4: Run fail, implement, run pass, full suite.**
- [ ] **Step 5: Commit** `feat(api): fail-closed prod_app with Entra ID and MFA enforcement (A4, S1)`.

### Task 14: Workbench sign-in with Entra ID (S1 web)

**Files:**
- Create: `web/auth.ts`, `web/app/api/auth/[...nextauth]/route.ts`, `docs/entra-app-registration.md`
- Modify: `web/lib/session.ts`, `web/package.json`, `web/app/(app)/layout.tsx`
- Test: `web/lib/session.test.ts`

**Interfaces:**
- Auth.js v5 with the Microsoft Entra ID provider (OIDC authorization code + PKCE), server-side JWT session in an encrypted, `HttpOnly`, `Secure`, `SameSite=Lax` cookie. Env: `AUTH_SECRET`, `AUTH_MICROSOFT_ENTRA_ID_ID`, `AUTH_MICROSOFT_ENTRA_ID_SECRET`, `AUTH_MICROSOFT_ENTRA_ID_ISSUER`, `ENTRA_API_SCOPE` (e.g. `api://<api client id>/Cases.ReadWrite`). The session stores the API access token and its expiry, refreshes it with the refresh token, and never exposes either to client components.
- `getSession()`: in `APP_ENV=dev` keeps today's dev-token behaviour; otherwise uses the Auth.js session and returns `null` if there's none (layout redirects to sign-in). `DEV_TOKENS` / `DEV_BEARER_TOKEN` are ignored unless `APP_ENV=dev`.
- `docs/entra-app-registration.md`: step-by-step for the user (two app registrations, API and web; the six app roles with exact values; the scope; redirect URIs `http://localhost:3000/api/auth/callback/microsoft-entra-id` and the pilot URL from Plan B; `amr` is included by default in access tokens; a Conditional Access policy "Require MFA" targeting both apps, using the user's Entra ID P1 trial). Nothing in it is done by Claude.

- [ ] **Step 1: Failing tests**: dev path unchanged; non-dev ignores `DEV_TOKENS`; non-dev with no Auth.js session returns `null`; with a mocked session returns the access token.
- [ ] **Step 2–4: Run fail, implement, run pass, lint and build.**
- [ ] **Step 5: Commit** `feat(web): Entra ID sign-in for non-dev environments (S1)`.
- [ ] **Step 6: STOP for the user.** The live sign-in check needs the user's app registrations. Report what to create (point to the doc) and continue with Task 15; the live check is done after the user creates them.

### Task 15: CI security gates (S2)

**Files:**
- Modify: `.github/workflows/ci.yml`
- Test: the workflow itself (run on the PR)

**Interfaces:**
- Every `uses:` pinned to a full commit SHA with the tag in a trailing comment (look the SHAs up with `gh api repos/<owner>/<repo>/git/ref/tags/<tag>`).
- New job `sbom`: `cyclonedx-py environment` for Python and `npx @cyclonedx/cyclonedx-npm` in `web/`, both uploaded as artifacts.
- New job `iac-scan`: Checkov on `infra/` (`--framework bicep`), failing on HIGH and CRITICAL; findings that apply only to a later Plan B change get a dated, commented skip in `.checkov.yaml`, never a blanket skip.
- Existing CodeQL, gitleaks, pip-audit, npm audit and Bicep lint unchanged. Workflow `permissions:` stays least-privilege (`contents: read`, plus `security-events: write` only for CodeQL).

- [ ] **Step 1: Make the changes.** Run `actionlint` locally if available.
- [ ] **Step 2: Commit** `ci: pin actions to SHAs, add SBOM and IaC scanning (S2)`. The run is checked when the PR is opened.

### Task 16: Synthetic-data attestation, document intake rules and masking check (S3, S8, S9)

**Files:**
- Create: `scripts/attest_synthetic.py`
- Modify: `db/documents.py:102-140`, `scripts/synth.py` (manifest fields), `.github/workflows/ci.yml` (attestation step on generated test data)
- Test: `tests/scripts/test_attest_synthetic.py`, `tests/db/test_documents.py`

**Interfaces:**
- `scripts/synth.py` and `scripts/synth_docs.py` write `generator_manifest.json`: generator name, version (git short SHA), seed, row counts, SHA-256 of every output file.
- `python -m scripts.attest_synthetic <input_dir> [--docs <docs_dir>] --out attestation.json` exits non-zero on any finding: a value matching an SSN pattern (`\b\d{3}-\d{2}-\d{4}\b`) outside the generator's known TIN format; any 13–19 digit run passing Luhn; a person name in `src_employees` not built from the generator's `FIRST`/`LAST` pools, or a vendor name not built from its `LAST`/`BIZ` pools; any file whose hash doesn't match the generator manifest. Writes a JSON attestation with counts, hashes and the generator manifest. The dev loader (`dev_app`) and `prod_app`'s pilot load path (Plan C) require a passing attestation.
- `db.documents.load_documents` refuses: extensions other than `.pdf`, files over 10 MB, PDFs containing `/JavaScript`, `/JS`, `/Launch`, `/EmbeddedFile`, `/URI` or `/OpenAction` actions, and audits `document_loaded` with each document's SHA-256 (one audit record per document).
- Masking check: a test that scans every MCP tool result, `agent_steps` row and export file produced by the pipeline tests for 9+ digit unmasked bank numbers (S9; the vendor tool already masks, so this pins it).

- [ ] **Step 1: Failing tests**: attestation passes on freshly generated data; fails with one planted Luhn-valid number, one planted SSN, one real-looking name not from the pools, one tampered file; each document rule refuses its case; the masking scan finds nothing.
- [ ] **Step 2–4: Run fail, implement, run pass, full suite.**
- [ ] **Step 5: Commit** `feat: synthetic-data attestation, document intake rules, masking check (S3, S8, S9)`.

### Task 17: System boundary and threat model update (S6)

**Files:**
- Create: `docs/system-boundary.md`
- Modify: `docs/threat-model.md`, `docs/architecture.md`

**Interfaces:**
- `docs/system-boundary.md`: the authorisation boundary (what's inside: API, worker, MCP servers, web, Postgres, Key Vault, storage, Monitor, Foundry endpoint as an external service), a Mermaid data-flow diagram with trust boundaries, data classification (synthetic only), and an SSP-lite table mapping each control named in the spec's section 5.1 and S1–S9 to where it's implemented (file and test) and its status.
- `docs/threat-model.md`: new threats and mitigations for this plan (token minting by verifiers, failed-call blind spots, kill switch misuse, export leakage, independence bypass, hostile citation labels) and placeholders for the contract agent and its documents, which Plan C fills.

- [ ] **Step 1: Write the documents**, citing the tests from Tasks 1–16 as evidence.
- [ ] **Step 2: Commit** `docs: system boundary, data flow and threat model for Phase 3A (S6)`.

---

## After the last task

Run the full Python suite, ruff, web lint/test/build and the Playwright hostile-label test. Then the final whole-branch review (most capable model), then the user decides whether to push and open a PR. Plan B (hosted environment) and Plan C (contracts and pilot kit) are written after this plan's PR is merged.
