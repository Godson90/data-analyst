# Phase 0/1 Foundation: Detection Engine + Secure Case API — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A locally runnable, tested foundation for the State Auditor's fraud-analytics app. It covers deterministic detection rules over AP/vendor data, a reproducible detection run, a tamper-evident audit log, a role-gated case API enforcing human verification and a two-person referral rule, a minimal case-queue UI, and Azure Government IaC scaffolding.

**Architecture:** A Python monorepo. `detection/` holds pure, versioned rules that read pandas DataFrames and return `Finding`s. The same contracts are ported to Spark in a later phase. `api/` is FastAPI with an injectable token verifier (Entra ID in prod, a local RSA key in tests), case-level ABAC, and a SHA-256 hash-chained audit log. `web/` is a Next.js case queue. `infra/` is Bicep for Azure Gov. No LLM or agents in this phase: those arrive in Phase 2 behind the API built here.

**Tech Stack:** Python 3.12+, pandas, pydantic v2, FastAPI, PyJWT[crypto], pytest, ruff, pip-audit; Next.js 16 + TypeScript + Vitest; Bicep; GitHub Actions (CodeQL, gitleaks).

**Spec:** `/Users/godson/.claude/plans/goofy-frolicking-spring-of-fe08eaaf-c60f-401b-9182-1a9b8b8f78ac.md` (copied into the repo as `docs/architecture.md` in Task 1). Diagram: https://claude.ai/artifact/S9HDeNnnmPs8ZJHXErMCqH

## Global Constraints

- The system flags and explains; it never alleges. User-facing finding text uses only "anomaly", "potential exception", "requires verification". The words `fraud`, `fraudulent`, `theft`, `stolen`, `embezzle*`, `kickback`, `criminal` must not appear in any `Finding.reason` or API case text (enforced by `detection/language.py`).
- Every finding carries `rule_id` and `rule_version`, plus the source row ids that produced it (`evidence_ids`). No finding exists without evidence.
- Money is `decimal.Decimal`, quantized to cents, never float.
- Referral requires a **supervisor** who is **not** the auditor who confirmed the case.
- Disposition `not_an_exception` requires a non-empty reason.
- Source systems are read-only: no code path writes to ingested data. Detection writes only to its own output folder.
- Secrets only from environment or Key Vault, never committed. `.env*` is git-ignored.
- Azure region parameter allowed values: `usgovvirginia`, `usgovarizona`, `usgovtexas`.
- Python ≥ 3.12, all deps pinned in `pyproject.toml` with `pip-audit` clean.

## Review Focus

1. **Voids, credits and reversals** (negative amounts, or a payment and its reversal) must not be flagged as duplicate payments. *Test:* Task 3 `test_reversal_pair_not_flagged`.
2. **Invoice numbers formatted differently** ("INV-00123", "inv 123", "000123") must be treated as the same invoice; a blank invoice number must never match another blank. *Test:* Task 3 `test_invoice_normalization_variants` and `test_blank_invoice_numbers_never_match`.
3. **Missing TIN, bank account or address** (nulls) must never produce a vendor–employee or exclusion match. Null equals nothing. *Test:* Task 5 `test_null_fields_never_match`.
4. **One person holding both roles**: a supervisor who confirmed a case cannot also approve its referral, and an auditor cannot read cases outside their assignments, even by guessing ids. *Test:* Task 8 `test_same_person_cannot_confirm_and_refer` and `test_unassigned_case_returns_404`.
5. **Audit log tampering**: editing, deleting or reordering any audit line must be detected. *Test:* Task 7 `test_verify_detects_edit_delete_reorder`.

---

## File Structure

```
pyproject.toml                    # deps, ruff, pytest config
.gitignore  SECURITY.md  README.md
.github/workflows/ci.yml          # lint, tests, pip-audit, gitleaks, CodeQL
docs/architecture.md              # copy of approved spec
docs/threat-model.md              # STRIDE + OWASP LLM/Agentic table (Phase 0 starter)
detection/
  __init__.py
  models.py        # Finding, money helpers
  schemas.py       # canonical columns + validate_frame()
  language.py      # neutral-language guardrail
  normalize.py     # invoice no., name, address, bank normalizers
  rules/__init__.py  # RULES registry
  rules/duplicate_payments.py
  rules/split_purchases.py
  rules/vendor_employee.py
  rules/exclusion_match.py
  run.py           # run_detection() + CLI, manifest
scripts/synth.py   # seeded synthetic AP data with known injected anomalies
api/
  __init__.py
  auth.py          # Principal, TokenVerifier, roles
  audit.py         # hash-chained AuditLog
  cases.py         # CaseStore, state machine
  main.py          # FastAPI app factory
web/               # Next.js case queue (Task 9)
infra/main.bicep  infra/modules/*.bicep  infra/main.parameters.json
tests/...          # mirrors package paths
```

---

### Task 1: Repo foundation, CI security gates, shared models

**Files:**
- Create: `pyproject.toml`, `.gitignore`, `SECURITY.md`, `README.md`, `.github/workflows/ci.yml`, `docs/architecture.md`, `docs/threat-model.md`, `detection/__init__.py`, `detection/models.py`, `detection/language.py`
- Test: `tests/detection/test_models.py`, `tests/detection/test_language.py`

**Interfaces:**
- Produces:
  - `money(x: str | int | Decimal) -> Decimal` (quantized to `Decimal("0.01")`, `ROUND_HALF_UP`)
  - `@dataclass(frozen=True) Finding(rule_id: str, rule_version: str, domain: str, entity_key: str, evidence_ids: tuple[str, ...], amount_at_risk: Decimal, reason: str, score: float)` with property `finding_id: str` = sha256 hex of `rule_id|rule_version|` + sorted evidence ids joined by `,`. `__post_init__` raises `ValueError` if `evidence_ids` is empty, `score` is outside [0, 1], or `assert_neutral(reason)` fails.
  - `language.BANNED: frozenset[str]`, `assert_neutral(text: str) -> None` (raises `AccusatoryLanguageError(ValueError)`; whole-word, case-insensitive; `embezzle` matches as a prefix)

- [ ] **Step 1:** `git init`, create `.venv` (`python3 -m venv .venv`), and write `pyproject.toml` (project `state-audit-analytics`, `requires-python>=3.12`, deps: pandas, pydantic>=2, fastapi, uvicorn, httpx, "pyjwt[crypto]", pyarrow; dev: pytest, ruff, pip-audit). `.gitignore` covers `.venv`, `.env*`, `out/`, `node_modules`, `.next`. Copy the spec to `docs/architecture.md`. Write the threat-model starter with STRIDE rows for: ingest, lakehouse, detection, API, web, future agent layer (prompt injection via invoice text, excessive agency, tool misuse).
- [ ] **Step 2: Write failing tests**
```python
def test_money_quantizes(): assert money("10.005") == Decimal("10.01")
def test_finding_id_stable_regardless_of_evidence_order():
    a = Finding("DUP_PAY","1.0.0","ap","V1",("p2","p1"),money(5),"Potential duplicate payment requires verification",0.9)
    b = replace(a, evidence_ids=("p1","p2")); assert a.finding_id == b.finding_id
def test_finding_requires_evidence(): with pytest.raises(ValueError): Finding(..., evidence_ids=(), ...)
def test_finding_rejects_accusatory_reason(): with pytest.raises(AccusatoryLanguageError): Finding(..., reason="Vendor committed fraud", ...)
@pytest.mark.parametrize("t",["FRAUD here","a kickback","embezzlement"])
def test_banned_words_rejected(t): with pytest.raises(AccusatoryLanguageError): assert_neutral(t)
def test_neutral_words_allowed(): assert_neutral("Potential exception requires verification")
def test_substring_not_banned(): assert_neutral("defrauded-free vendor id FRAUDX9") is None  # whole-word only
```
  The last test pins whole-word matching: `defrauded` and `FRAUDX9` are not the word `fraud`.
- [ ] **Step 3:** Run `.venv/bin/pytest tests/detection -q`. Expected: FAIL (ImportError).
- [ ] **Step 4:** Implement `detection/models.py` and `detection/language.py`.
- [ ] **Step 5:** Run `.venv/bin/pytest -q && .venv/bin/ruff check .`. Expected: all pass, no lint errors.
- [ ] **Step 6:** Write `ci.yml` with jobs: `python` (ruff, pytest, `pip-audit`), `secrets` (gitleaks-action), `codeql` (python, javascript), `web` (added in Task 9), and `infra` (`az bicep build`, added in Task 10). Write `SECURITY.md` (private disclosure contact placeholder `[SECURITY CONTACT]`, supported versions).
- [ ] **Step 7:** Commit `chore: repo foundation, CI security gates, Finding model`.

### Task 2: Canonical schemas, normalizers, synthetic data

**Files:**
- Create: `detection/schemas.py`, `detection/normalize.py`, `scripts/synth.py`
- Test: `tests/detection/test_schemas.py`, `tests/detection/test_normalize.py`, `tests/scripts/test_synth.py`

**Interfaces:**
- Produces:
  - `PAYMENT_COLS = ("payment_id","vendor_id","invoice_no","invoice_date","pay_date","amount","agency","po_id","cardholder_id")`
  - `VENDOR_COLS = ("vendor_id","name","tin","address","bank_account","phone")`
  - `EMPLOYEE_COLS = ("employee_id","name","address","bank_account","phone")`
  - `EXCLUSION_COLS = ("source","name","tin")` (optional extra column `excluded_on`, a date)
  - `validate_frame(df: pd.DataFrame, cols: tuple[str, ...], key: str) -> pd.DataFrame`: raises `SchemaError(ValueError)` on missing columns or duplicate/null `key`. Returns a copy with `amount` converted to `Decimal` via `money` and date columns parsed to `datetime64`.
  - `norm_invoice(s: str | None) -> str | None` (upper case, strip non-alphanumerics, strip leading `INV`, strip leading zeros; empty → `None`)
  - `norm_text(s: str | None) -> str | None` (casefold, collapse whitespace, strip punctuation, expand `st→street`, `ave→avenue`, `ste→suite`; empty → `None`)
  - `norm_digits(s: str | None) -> str | None` (digits only; empty → `None`)
  - `scripts/synth.py: generate(seed: int = 7, n_payments: int = 5000) -> dict[str, pd.DataFrame]` with keys `payments`, `vendors`, `employees`, `exclusions`, `truth`. `truth` has columns `rule_id`, `payment_ids` (comma-joined) and holds exactly 25 DUP_PAY, 10 SPLIT_PO, 5 VEND_EMP and 5 EXCL_MATCH injected cases, plus 20 reversal pairs that must NOT be flagged. CLI: `python -m scripts.synth --out data/synth`.

- [ ] **Step 1: Failing tests**: `norm_invoice` on `["INV-00123","inv 123","000123","123"]` all return `"123"`; `norm_invoice("")` and `norm_invoice(None)` return `None`; `norm_text("12 Main St.")` equals `norm_text("12  main street")`; `validate_frame` raises on a missing `amount` column and on a duplicate `payment_id`; `generate(7)` is deterministic (two calls produce equal frames) and `truth` counts match the numbers above.
- [ ] **Step 2:** Run the tests. Expected: FAIL.
- [ ] **Step 3:** Implement. Synth uses `numpy.random.default_rng(seed)`, Faker-free (static name lists), and amounts as strings so `validate_frame` converts them.
- [ ] **Step 4:** Run the tests. Expected: PASS.
- [ ] **Step 5:** Commit `feat(detection): canonical schemas, normalizers, synthetic data`.

### Task 3: Rule — duplicate payments (`DUP_PAY` v1.0.0)

**Files:** Create `detection/rules/__init__.py`, `detection/rules/duplicate_payments.py`; Test `tests/detection/rules/test_duplicate_payments.py`

**Interfaces:**
- Consumes: `Finding`, `money`, `norm_invoice`, validated payments frame.
- Produces:
  - Rule protocol `Rule = Callable[[dict[str, pd.DataFrame]], list[Finding]]` with module attributes `RULE_ID`, `RULE_VERSION`
  - `RULES: dict[str, Rule]` registry in `detection/rules/__init__.py`
  - `duplicate_payments(data, window_days: int = 90) -> list[Finding]`

Logic: within each `vendor_id`, group payments with `amount > 0` that share the same normalized invoice (not `None`) and the same amount and fall within `window_days`. Each group of 2+ is one finding. `amount_at_risk` = sum − max. A positive payment cancelled by a matching negative of the same vendor, invoice and |amount| is a reversal pair: drop both before grouping. Score: 0.95 for the same invoice and amount, 0.75 for the same amount and an invoice-number edit distance of ≤ 1 (second pass).

- [ ] **Step 1: Failing tests**: `test_exact_duplicate_flagged` (2 rows → 1 finding, at-risk = one amount, evidence = both ids); `test_invoice_normalization_variants` ("INV-0042" and "42" are the same); `test_reversal_pair_not_flagged`; `test_blank_invoice_numbers_never_match`; `test_outside_window_not_flagged` (91 days apart); `test_reason_is_neutral` (reason contains "requires verification"); `test_synth_recall` (on `generate(7)` every DUP_PAY truth case is found and no reversal-pair id appears in any finding).
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement and register in `RULES`.
- [ ] **Step 4:** Run. Expected: PASS.
- [ ] **Step 5:** Commit `feat(detection): duplicate payment rule`.

### Task 4: Rule — split purchases (`SPLIT_PO` v1.0.0)

**Files:** Create `detection/rules/split_purchases.py`; Test `tests/detection/rules/test_split_purchases.py`

**Interfaces:** `split_purchases(data, threshold: Decimal = money(5000), window_days: int = 7, min_parts: int = 2) -> list[Finding]`. The threshold is a parameter because each State sets its own procurement limit.

Logic: per (`vendor_id`, `agency`, or `cardholder_id` when present), consider payments each `< threshold` within a rolling `window_days`. Flag when 2+ fall together and their sum is ≥ `threshold`. Emit one finding per maximal group (no overlapping duplicates). `amount_at_risk` = group sum. Score 0.6 + 0.1 × (parts − 2), capped at 0.9.

- [ ] **Step 1: Failing tests**: `test_two_parts_over_threshold_flagged` (2,600 + 2,600 within 3 days); `test_single_payment_over_threshold_not_split` (6,000 alone is not flagged); `test_parts_spread_beyond_window_not_flagged`; `test_overlapping_windows_emit_one_finding` (4 parts on days 1–4 → 1 finding with 4 evidence ids); `test_threshold_parameter_respected`; `test_synth_recall`.
- [ ] **Steps 2–5:** Run (FAIL) → implement + register → run (PASS) → commit `feat(detection): split purchase rule`.

### Task 5: Rules — vendor–employee match (`VEND_EMP`) and exclusion list match (`EXCL_MATCH`), v1.0.0

**Files:** Create `detection/rules/vendor_employee.py`, `detection/rules/exclusion_match.py`; Test `tests/detection/rules/test_vendor_employee.py`, `tests/detection/rules/test_exclusion_match.py`

**Interfaces:**
- `vendor_employee(data) -> list[Finding]`: match a vendor to an employee on normalized `bank_account` (score 0.9), `address` (0.6) or `phone` (0.5). Use the max score when several fields match and list each matched field in the reason. `entity_key = vendor_id`; `evidence_ids` = `vendor:<id>`, `employee:<id>`, plus that vendor's payment ids. `amount_at_risk` = the vendor's total payments.
- `exclusion_match(data) -> list[Finding]`: a TIN match (`norm_digits`) scores 0.95; a name-only match (`norm_text` equality) scores 0.5, and its reason says "name-only match, confirm identity". Only payments dated **after** the exclusion date count toward `amount_at_risk` when an `excluded_on` column is present.

- [ ] **Step 1: Failing tests**: `test_shared_bank_account_flagged`; `test_address_variants_match` ("12 Main St." vs "12 main street"); `test_null_fields_never_match` (vendor and employee both with null bank/address/phone → no finding; same for a null TIN in exclusions); `test_tin_match_beats_name_match`; `test_name_only_reason_says_confirm_identity`; `test_synth_recall` for both rules.
- [ ] **Steps 2–5:** Run (FAIL) → implement + register both → run (PASS) → commit `feat(detection): vendor-employee and exclusion rules`.

### Task 6: Reproducible detection run + CLI

**Files:** Create `detection/run.py`; Test `tests/detection/test_run.py`

**Interfaces:**
- `run_detection(data: dict[str, pd.DataFrame], rules: dict[str, Rule] | None = None) -> RunResult`
- `@dataclass RunResult(findings: list[Finding], manifest: dict)`. The manifest holds `run_id` (uuid4), `started_at` (UTC ISO), `rule_versions: dict[str,str]`, `input_sha256: dict[str,str]` (hash of each frame via `pd.util.hash_pandas_object(df, index=False).values.tobytes()`), `finding_count`, and `code_version` (from `git rev-parse HEAD`, or `"unknown"`).
- Findings are sorted by `score` descending, then `amount_at_risk` descending, then `finding_id`.
- `write_run(result: RunResult, out_dir: Path) -> Path` writes `<out_dir>/<run_id>/findings.parquet` and `manifest.json` and refuses to overwrite (`FileExistsError`).
- CLI: `python -m detection.run --input data/synth --out out/runs`

- [ ] **Step 1: Failing tests**: `test_same_input_same_findings` (two runs → identical `finding_id` lists and identical `input_sha256`); `test_input_change_changes_hash`; `test_manifest_lists_every_rule_version`; `test_write_run_refuses_overwrite`; `test_ranking_order`; `test_cli_end_to_end` (subprocess on a `tmp_path` synth dataset exits 0 and writes both files).
- [ ] **Steps 2–5:** Run (FAIL) → implement → run (PASS) → commit `feat(detection): reproducible run with manifest`.

### Task 7: Tamper-evident audit log

**Files:** Create `api/__init__.py`, `api/audit.py`; Test `tests/api/test_audit.py`

**Interfaces:**
- `AuditLog(path: Path)`: append-only JSON Lines. Each record: `seq`, `ts` (UTC ISO), `actor`, `action`, `target`, `detail: dict`, `prev_hash`, `hash`. `hash = sha256(canonical_json(record without hash))`, and the first record's `prev_hash = "0"*64`.
- `append(actor: str, action: str, target: str, detail: dict) -> dict` (thread-safe via `threading.Lock`; the file is opened in `"a"` mode only)
- `verify() -> tuple[bool, int | None]`: `(True, None)`, or `(False, first_bad_seq)`.
- This file is the local stand-in; production ships each line to immutable (WORM) Azure Blob storage. Note that in a docstring.

- [ ] **Step 1: Failing tests**: `test_chain_verifies`; `test_verify_detects_edit_delete_reorder` (parametrized: change a detail value, delete line 2, swap lines 2 and 3; each returns `(False, n)`); `test_concurrent_appends_keep_chain` (8 threads × 50 appends → verifies, 400 records).
- [ ] **Steps 2–5:** Run (FAIL) → implement → run (PASS) → commit `feat(api): hash-chained audit log`.

### Task 8: Case API with RBAC, case-level access and the two-person referral rule

**Files:** Create `api/auth.py`, `api/cases.py`, `api/main.py`; Test `tests/api/test_auth.py`, `tests/api/test_cases_api.py`, `tests/api/conftest.py` (RSA test keypair and token factory)

**Interfaces:**
- `auth.py`: `Role(StrEnum)`: `auditor`, `supervisor`, `data_steward`, `admin`, `oversight`. `@dataclass(frozen=True) Principal(user_id: str, roles: frozenset[Role])`. `class TokenVerifier(Protocol): def verify(self, token: str) -> Principal`. `JwtVerifier(public_key_or_jwks_url: str, audience: str, issuer: str)` checks RS256 only and requires `exp`, `aud`, `iss`; roles come from the `roles` claim (Entra app roles). Unknown roles are ignored. Missing or invalid token → 401.
- `cases.py`: `CaseState(StrEnum)`: `open`, `confirmed`, `not_an_exception`, `needs_follow_up`, `referral_approved`. `Case(case_id=finding_id, finding: Finding, assignees: set[str], state, confirmed_by: str | None, history: list)`. `CaseStore.from_findings(findings, assignments: dict[str, set[str]])`. Allowed transitions: `open → confirmed | not_an_exception | needs_follow_up`; `needs_follow_up → confirmed | not_an_exception`; `confirmed → referral_approved` (supervisor only, `user_id != confirmed_by`). Every other transition raises `InvalidTransition`.
- `main.py`: `create_app(store: CaseStore, audit: AuditLog, verifier: TokenVerifier) -> FastAPI`. Endpoints:
  - `GET /cases`: auditors see only cases they are assigned to; supervisors and oversight see all; data stewards and admins get 403 (no case-data access).
  - `GET /cases/{id}`: returns **404** (not 403) when the case exists but is not visible to the caller, so ids can't be probed.
  - `POST /cases/{id}/disposition` body `{"state": CaseState, "reason": str}`: auditor or supervisor, must be visible to the caller; `not_an_exception` with a blank reason → 422.
  - `POST /cases/{id}/referral`: supervisor only.
  - Every request that reaches a handler (including 403/404 outcomes) appends an audit record: `action` = `list_cases` / `read_case` / `disposition` / `referral`, `detail.outcome` = the HTTP status.
  - Responses set `Cache-Control: no-store`. CORS is limited to the `WEB_ORIGIN` env var.
  - `dev_app() -> FastAPI`: a factory (run with `uvicorn api.main:dev_app --factory`). It raises `RuntimeError` unless `APP_ENV=dev`, loads the newest run under `out/runs`, assigns cases round-robin to `auditor-1` and `auditor-2`, and verifies with the PEM in `DEV_JWT_PUBLIC_KEY`. Test `test_dev_app_refuses_outside_dev`.

- [ ] **Step 1: Failing tests**: `test_missing_token_401`; `test_wrong_audience_401`; `test_hs256_token_rejected` (algorithm confusion); `test_auditor_sees_only_assigned`; `test_unassigned_case_returns_404`; `test_steward_forbidden_403`; `test_dismiss_requires_reason_422`; `test_auditor_cannot_refer_403`; `test_same_person_cannot_confirm_and_refer` (a supervisor confirms, then the same supervisor's referral → 409); `test_two_person_referral_succeeds`; `test_referral_from_open_state_409`; `test_every_action_audited_and_chain_valid` (after the scenario, `audit.verify() == (True, None)` and the action counts match).
- [ ] **Steps 2–5:** Run (FAIL) → implement → run (PASS) → commit `feat(api): role-gated case API with two-person referral`.

### Task 9: Minimal auditor workbench (case queue)

**Files:** Create `web/` via `npx create-next-app@latest web --ts --app --eslint --no-tailwind --use-npm --yes`, then `web/lib/cases.ts`, `web/app/page.tsx`, `web/app/cases/[id]/page.tsx`; Test `web/lib/cases.test.ts` (Vitest)

**Interfaces:**
- `web/lib/cases.ts`: `type CaseSummary = { case_id: string; rule_id: string; entity_key: string; amount_at_risk: string; score: number; state: string; reason: string }`; `formatMoney(s: string): string` (string-based, no float math, US-style grouping with 2 decimals); `stateLabel(s: string): string` (`not_an_exception` → "Not an exception", `referral_approved` → "Referral approved", and so on); `fetchCases(apiBase: string, token: string): Promise<CaseSummary[]>`.
- Pages fetch server-side with the bearer token from the session. In this phase the token comes from the `DEV_BEARER_TOKEN` env var, and the code marks a TODO for Entra (MSAL) in Phase 2. API text is rendered as React text only, never `dangerouslySetInnerHTML`. The queue shows a fixed banner: "Flags are anomalies that require auditor verification. They are not findings of wrongdoing."
- Before writing pages, read `web/node_modules/next/dist/docs/` for the installed version's App Router data-fetching API.

- [ ] **Step 1: Failing tests**: `formatMoney("1234567.5")` returns `"$1,234,567.50"`; `formatMoney("-20")` returns `"-$20.00"`; `stateLabel("not_an_exception")` returns `"Not an exception"`; `fetchCases` sends an `Authorization: Bearer` header and throws on a non-2xx response (mock `fetch`).
- [ ] **Steps 2–5:** `npx vitest run` (FAIL) → implement lib + pages → `npx vitest run && npm run build` (PASS) → commit `feat(web): case queue`. Add the `web` CI job (`npm ci`, `vitest run`, `npm run build`, `npm audit --audit-level=high`).

### Task 10: Azure Government IaC scaffold (Phase 0)

**Files:** Create `infra/main.bicep`, `infra/modules/network.bicep`, `infra/modules/keyvault.bicep`, `infra/modules/storage.bicep`, `infra/modules/monitor.bicep`, `infra/main.parameters.json`

**Interfaces:**
- `main.bicep` params: `location` (`@allowed(['usgovvirginia','usgovarizona','usgovtexas'])`), `env` (`@allowed(['dev','test','prod'])`), `prefix` (3–8 chars).
- network: a VNet with `snet-app`, `snet-data` and `snet-pe` subnets, and an NSG that denies inbound traffic from the Internet.
- keyvault: RBAC authorization, purge protection on, soft delete for 90 days, `publicNetworkAccess: 'Disabled'`, private endpoint.
- storage: ADLS Gen2 (`isHnsEnabled`), `allowBlobPublicAccess: false`, `minimumTlsVersion: 'TLS1_2'`, `publicNetworkAccess: 'Disabled'`, `allowSharedKeyAccess: false`, an `audit` container with a time-based immutability policy (WORM, 2555 days as a parameter; confirm the State's records retention), and a private endpoint.
- monitor: a Log Analytics workspace, with diagnostic settings from Key Vault and storage sent there.
- No deployment in this phase. The output is validation only.

- [ ] **Step 1:** Write the modules.
- [ ] **Step 2:** Run `az bicep build --file infra/main.bicep --stdout > /dev/null`. Expected: exit 0, no warnings about public access. Also run `az bicep lint --file infra/main.bicep`. Expected: no errors.
- [ ] **Step 3:** Add the `infra` CI job running the same two commands. Commit `feat(infra): Azure Government foundation scaffold`.

---

## Final verification (end of plan)

1. `python -m scripts.synth --out data/synth && python -m detection.run --input data/synth --out out/runs`: exits 0, prints the finding count. Recall = 100% of injected truth cases and 0 reversal pairs flagged (asserted in the tests; repeat by hand once).
2. `.venv/bin/pytest -q && .venv/bin/ruff check . && .venv/bin/pip-audit`: all green.
3. Start the API locally (`APP_ENV=dev uvicorn api.main:dev_app --factory`, which loads the latest run and a dev keypair) and the web app. Open the queue as an auditor token: only assigned cases appear. Confirm a case as supervisor A, then try the referral as A (409) and as B (200). Run `audit.verify()` → `(True, None)`.
4. `az bicep build` and `az bicep lint` are clean.
5. A whole-branch review (superpowers:requesting-code-review) before calling Phase 0/1 done.
