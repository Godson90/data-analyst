# Phase 3A Plan B: Hosted Pilot Environment Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the workbench deployable, from code and by the user only, to a hub-and-spoke pilot environment on Azure commercial (synthetic data), and close the Plan A carry-overs that block a hosted pilot.

**Architecture:** Two halves. First the application is made host-ready: the worker writes run provenance, every service authenticates to Postgres with its managed identity and checks its own role, tool servers read run-token public keys from Key Vault, the web app gets a CSP, and every service ships as a non-root container image published to GitHub Container Registry with provenance and SBOM attestations. Then `infra/` grows a hub (Azure Firewall Basic, Application Gateway WAF_v2, Azure Monitor Private Link Scope, shared private DNS) peered to the existing spoke, which gains an internal Container Apps environment running web, API, worker and three tool servers plus bootstrap and load jobs. A GitHub Actions deploy workflow (OIDC, what-if, manual approval) is the only way anything reaches Azure, and the user runs it.

**Tech Stack:** Bicep (az CLI 2.90, Bicep pinned), Azure Container Apps (workload profiles, Consumption), Azure Firewall Basic, Application Gateway WAF_v2, PostgreSQL Flexible Server 17 (Entra-only auth), Key Vault, Log Analytics + AMPLS, GitHub Actions (OIDC, environments, artifact attestations), Docker/BuildKit, Trivy, PSRule for Azure, Checkov 3.4.20, Python 3.12 (FastAPI, psycopg 3.3 / psycopg_pool 3.3, azure-identity 1.27), Next.js 16.5 / Auth.js v5.

**Spec:** `docs/superpowers/specs/2026-12-27-phase-3a-foundation-and-contracts-design.md` (§5.5 hosted pilot environment, S5 network exposure, A1/A3/A4/A5 where they meet the hosted environment). Plan B carry-overs: memory `phase-3a-carryovers` ("Plan B" list). Plan A: `docs/superpowers/plans/2026-12-28-phase-3a-plan-a-foundation.md`.

## Global Constraints

- Synthetic data only. Real contracts, vendor or personal data never go to commercial Azure.
- Claude never runs `az deployment`, `az login`, `az ... create/update/delete` against a subscription, or the deploy workflow. Every Azure change, role assignment and spend is approved and run by the user. Local `az bicep build/lint` and `az deployment ... what-if` are not run by Claude either (what-if needs a login); the workflow runs what-if for the user.
- Never lock the storage immutability policy (spec 5.4: locked later by the records officer).
- Hub VNet holds: Azure Firewall (Basic SKU), Application Gateway WAF_v2 (OWASP rule set, Prevention mode, the only public ingress, TLS-terminated), the shared private DNS zones, an Azure Monitor Private Link Scope. No Bastion, no jump box.
- Spoke VNet (existing `network.bicep`, peered to the hub) holds an internal Container Apps environment (no public endpoint), private endpoints for PostgreSQL, Key Vault and storage, and NSGs that deny internet inbound. All spoke egress goes to the firewall by UDR `0.0.0.0/0`.
- Firewall egress allow-list (application rules only; Basic has no DNS proxy or network FQDN rules): the Foundry model endpoint host (parameter), Entra ID (`login.microsoftonline.com`, `*.login.microsoftonline.com`, `*.login.microsoft.com`, `login.microsoft.com`, `*.identity.azure.net`), container images (`ghcr.io`, `pkg-containers.githubusercontent.com`, `mcr.microsoft.com`, `*.data.mcr.microsoft.com`), Container Apps platform (`packages.aks.azure.com`, `acs-mirror.azureedge.net`). Nothing else.
- Each service runs as its own user-assigned managed identity; Key Vault access is limited to that service's own secrets or keys.
- Migrations run as a separate Container Apps job under the migration (Entra admin) identity. API and worker log in as members of `app_runtime`; each tool server logs in as its own member of `mcp_reader` with `default_transaction_read_only`. No app identity can run DDL.
- One container image per service, non-root (UID 10001), built and scanned in CI, with an SBOM and build provenance attested. Images live in GitHub Container Registry (user decision 2026-12-30) and are deployed by digest only, never by tag.
- Public web address: the user's own subdomain with the user's own certificate (user decision 2026-12-30). The certificate (PFX) reaches Key Vault through the deployment as a secure parameter; Application Gateway reads it with its managed identity.
- Deploy: GitHub Actions, OIDC federation (no stored cloud credentials), `what-if` first, then deploy only after manual approval in the protected GitHub environment `pilot`.
- Cost guide (spec 5.5): about $800-900 a month around the clock. A budget with alerts is part of the deployment, and start/stop scripts exist for firewall and Application Gateway. The user approves the monthly cost before the first deployment.
- `prod_app()` and the worker refuse `APP_ENV=dev`, any `DEV_*` variable, `AGENT_TOOLS=inprocess`, and a local run-token signing key in pilot/prod.
- Copy rule for any user-facing text: flags are anomalies or potential exceptions that require verification; never "fraud", "inflated", "kickback", "bid rigging".
- Commit trailers on every commit: `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` and `Claude-Session: https://claude.ai/code/session_01Q3iUdLCDgByB4tP29vuCZW`. Never stage repo-root `package.json`, `package-lock.json`, `.mcp.json`, `.playwright-mcp/`, `.vscode/`, `.claude/`. Never read `.env` or `.env.*`.
- Test commands: pytest `DATABASE_URL=postgresql://audit:audit@127.0.0.1:5433/audit_test .venv/bin/python -m pytest -q -p no:cacheprovider`; ruff `.venv/bin/ruff check .`; web `cd web && npm run lint && npm test && npm run build`; e2e `cd web && DATABASE_URL=postgresql://audit:audit@127.0.0.1:5433/audit_test npm run e2e`; infra `RUN_INFRA_TESTS=1 .venv/bin/python -m pytest -q -p no:cacheprovider tests/infra`. Never run two pytest processes, or pytest and e2e, at once (shared test DB). e2e needs the local `next dev` on port 3000 stopped.

## Rulings made while planning (the user can overturn any)

- **RB1 Images on GHCR (user decision).** Images are public packages of the public repo: they hold only code that is already public and never a secret or data. They are referenced by `sha256` digest. The deploy job runs `gh attestation verify` on every digest before deploying.
- **RB2 Tool servers read the run-token public key from Key Vault.** Key Vault has public access disabled, so an operator cannot run the runbook's `az keyvault key download` from a laptop. Each tool server's identity gets a custom role with only `Microsoft.KeyVault/vaults/keys/read` on the run-token key, and loads every enabled version's public key at start and every 10 minutes. No private-key operation is granted. The rotation runbook changes accordingly. Cost if wrong: tool servers hold one more read permission than Plan A intended.
- **RB3 Foundry by managed identity, not key.** The worker's identity needs `Cognitive Services User` on the user's existing Foundry resource (a user action; the resource may sit outside this resource group). No Foundry key is stored. Cost if wrong: the user must create a Key Vault secret path instead.
- **RB4 Postgres is Entra-only.** Services connect with a managed-identity access token as the password (scope `https://ossrdbms-aad.database.windows.net/.default`), fetched per new connection. The bootstrap identity and the user's admin group are the server's Entra administrators.
- **RB5 Log query stays private.** Per S5, the workspace disables public ingestion and query. Operators get alert emails (action group). A deploy parameter `monitorQueryAccess` (default `Disabled`) can open query access temporarily under a change record. Diagnostic settings and alert rules run on the Azure backbone and are unaffected.
- **RB6 Timeouts charge an upper estimate.** A model call that times out may still be billed, so the gateway charges `max_tokens + ceil(request_bytes / 3)` against the run budget and the daily cap, and records `tokens_estimated: true`.
- **RB7 A pilot load job seeds synthetic data** (generate, attest, detect, load, seed cases round-robin to the directory's auditors) so the environment can start and be smoke-tested. Plan C's pilot kit replaces its dataset.
- **RB8 Region `eastus`**, Consumption workload profile only. If Firewall Basic is not offered in `eastus` at deploy time, use `eastus2` (parameter).
- **RB9 Internal TLS.** Container Apps peer-to-peer encryption is on; the API, tool servers and worker have internal-only ingress (or none). Only the web app is reachable from Application Gateway.

## Review Focus

1. **Token expiry on long-lived connections.** A pooled Postgres connection outlives its one-hour Entra token. Existing connections keep working (Postgres checks the password only at login), but every new connection must fetch a fresh token. Task 3 tests that two connects an hour apart (fake clock) request two tokens.
2. **Firewall allow-list too tight to boot.** A missing platform FQDN stops images pulling or identities getting tokens, and the environment never starts. Task 11 asserts the exact list in the compiled ARM, and the deploy runbook's smoke test checks each app's revision is `Running`.
3. **Retry of a dossier job after the worker crashed mid-run.** The first attempt may already have written provenance; the retry must not overwrite it with different prompt hashes. Task 1 tests the second attempt leaves the first provenance.
4. **CSP breaks the app.** A nonce-based CSP blocks next-themes' inline script and Next's own scripts if the nonce is not passed through. Task 7 runs the full e2e suite under the production CSP (`next build && next start`) and asserts no CSP violations in the console.
5. **Key rotation while tokens are in flight.** A tool server that loaded keys before a rotation must accept tokens signed by the new version within the refresh window. Task 5 tests a key added after load is picked up on the next refresh and an unknown `kid` triggers one immediate refresh.

---

## Part 1: Application host-readiness

### Task 1: The worker writes run provenance (pilot blocker)

**Files:**
- Modify: `api/main.py:680-690` (the `INSERT INTO agent_runs` for a dossier request), `agents/dossier_job.py` (`run_dossier`)
- Test: `tests/agents/test_dossier_job.py`, `tests/api/test_dossier_api.py` (whichever holds the dossier-request tests; find with `grep -rln "dossier_run_requested" tests`)

**Interfaces:**
- Consumes: `agents.pipeline.provenance() -> dict` (unchanged).
- Produces: `agents.dossier_job.record_provenance(pool, run_id: str) -> None`: sets `agent_runs.provenance` only where it is NULL.

Why: the API and worker are separate images in the hosted environment. The prompts and models that produced a run are the worker's, so the API must not stamp them.

- [ ] **Step 1: Write the failing tests**

```python
def test_dossier_request_leaves_provenance_null(...):
    # POST /cases/{id}/dossier -> 202; SELECT provenance FROM agent_runs WHERE run_id = ... is None

def test_worker_records_provenance_at_run_start(...):
    # run_dossier(job, deps) with the scripted provider; provenance == agents.pipeline.provenance()

def test_retry_keeps_first_provenance(...):
    # UPDATE agent_runs SET provenance = '{"graph_version": "old"}'; run record_provenance; still "old"
```

- [ ] **Step 2: Run them and see them fail** (`... -k "provenance"`).
- [ ] **Step 3: Implement.** API inserts `provenance` as NULL. `record_provenance` runs `UPDATE agent_runs SET provenance = %s WHERE run_id = %s AND provenance IS NULL` in its own transaction; `run_dossier` calls it before the first agent step. The dossier GET and export already read `agent_runs.provenance` and show `null` until the worker starts; check the web dossier panel renders a null provenance (it already handles `prov = None`).
- [ ] **Step 4: Run the dossier and export tests** (`tests/agents tests/api -k "dossier or export"`), expect PASS.
- [ ] **Step 5: Commit** `fix(agents): worker records run provenance at run start`.

### Task 2: Worker hardening: start-up refusals, timeout usage, verification log events

**Files:**
- Modify: `agents/worker.py` (`check_worker_env`), `agents/gateway.py` (timeout path, around line 141), `db/verify_audit.py` (`run_full_verify`)
- Test: `tests/agents/test_worker.py`, `tests/agents/test_gateway.py`, `tests/db/test_verify_audit.py`

**Interfaces:**
- Produces: `check_worker_env()` also raises `RuntimeError("AGENT_TOOLS=inprocess is not allowed in pilot")` (or `prod`). Log event contract used by Task 12's alerts: one JSON object per line on stdout from logger `audit.verify`: `{"event": "audit_verify", "ok": bool, "bad_seq": int|null, "head_seq": int, "interval_seconds": int}` after every scan.

- [ ] **Step 1: Failing tests**

```python
def test_pilot_worker_refuses_inprocess_tools(monkeypatch):
    monkeypatch.setenv("APP_ENV", "pilot"); monkeypatch.setenv("AGENT_TOOLS", "inprocess")
    monkeypatch.setenv("MCP_RUN_TOKEN_KEY_VAULT_KEY_ID", "https://kv/keys/k/1")
    with pytest.raises(RuntimeError, match="AGENT_TOOLS=inprocess is not allowed in pilot"):
        check_worker_env()

def test_timeout_charges_upper_estimate(...):
    # provider raises httpx.TimeoutException; req.max_tokens=1000, canonical request body = 3000 bytes
    # -> attempt record outcome "timeout", tokens == 1000 + 1000, detail["tokens_estimated"] is True,
    #    token_usage_daily increased by 2000, run tokens_used increased by 2000

def test_scan_emits_one_json_event(caplog, ...):
    # run_full_verify(pool, audit, 300) -> exactly one record on logger "audit.verify",
    # json.loads(msg) == {"event": "audit_verify", "ok": True, "bad_seq": None, "head_seq": <head>, "interval_seconds": 300}
```

- [ ] **Step 2: Run, see them fail.**
- [ ] **Step 3: Implement.** The estimate uses the same canonical request body the gateway already hashes. Configure the `audit.verify` logger in the worker's `main()` with a plain `%(message)s` stdout handler so the line is valid JSON; keep the existing `LOG.error` on failure.
- [ ] **Step 4: Run `tests/agents tests/db`, PASS.**
- [ ] **Step 5: Commit** `fix(agents): refuse inprocess tools in pilot, charge timeouts, log scans as JSON`.

### Task 3: Entra-authenticated Postgres connections

**Files:**
- Modify: `db/pool.py`, `agents/pipeline.py` (`checkpoint_pool`), `mcp_servers/common.py` (its pool), every `psycopg.connect(url...)` in `db/*.py` and `scripts/*.py` that a hosted job runs (`db/migrate.py`, `db/load_inputs.py`, `db/load_documents.py`, `db/export_audit.py`, `scripts/provision_db_roles.py`)
- Test: `tests/db/test_pool.py` (new)

**Interfaces:**
- Produces in `db/pool.py`:
  - `ENTRA_AUTH_ENV = "DATABASE_ENTRA_AUTH"` (value `"1"` turns it on).
  - `POSTGRES_TOKEN_SCOPE = "https://ossrdbms-aad.database.windows.net/.default"`.
  - `connect_kwargs(credential=None) -> dict`: `{}` when Entra auth is off; otherwise `{"password": <fresh token>, "sslmode": "require"}`, a new token per call (the credential caches until near expiry).
  - `connect(url: str, **kw) -> psycopg.Connection`: `psycopg.connect(url, **connect_kwargs(), **kw)`.
  - `make_pool(...)` passes a callable `kwargs` to `ConnectionPool` (psycopg_pool 3.3 accepts a callable) that merges `connect_kwargs()` with the existing `autocommit`/`row_factory`.
  - Credential: `azure.identity.ManagedIdentityCredential(client_id=os.environ["AZURE_CLIENT_ID"])`, built once per process.
- The DSN carries user, host and database only (`postgresql://<identity-name>@<server>.postgres.database.azure.com/audit`); no password is ever in a URL or env var in pilot.

- [ ] **Step 1: Failing tests** (fake credential; no Azure calls)

```python
def test_off_by_default(monkeypatch): monkeypatch.delenv("DATABASE_ENTRA_AUTH", raising=False); assert connect_kwargs() == {}

def test_fresh_token_per_connection(monkeypatch):
    monkeypatch.setenv("DATABASE_ENTRA_AUTH", "1")
    cred = FakeCredential(tokens=["t1", "t2"])
    assert connect_kwargs(cred) == {"password": "t1", "sslmode": "require"}
    assert connect_kwargs(cred)["password"] == "t2"
    assert cred.scopes == [POSTGRES_TOKEN_SCOPE, POSTGRES_TOKEN_SCOPE]

def test_pool_kwargs_is_callable_and_keeps_row_factory(monkeypatch):
    # make_pool with ConnectionPool patched: kwargs is callable; kwargs()["row_factory"] is dict_row,
    # kwargs()["autocommit"] is False, and "password" in kwargs() when Entra auth is on

def test_no_direct_psycopg_connect_left():
    # grep-style: no module under db/, scripts/, agents/, api/, mcp_servers/ calls psycopg.connect( except db/pool.py
```

- [ ] **Step 2: Run, see them fail.**
- [ ] **Step 3: Implement** and switch every listed call site to `db.pool.connect` / `make_pool`. `checkpoint_pool` builds its `ConnectionPool` with the same callable kwargs.
- [ ] **Step 4: Run the full pytest suite** (the call-site changes touch loaders and migrations), PASS.
- [ ] **Step 5: Commit** `feat(db): managed-identity tokens for Postgres connections`.

### Task 4: Each service checks its own database role at start

**Files:**
- Create: `db/roles.py`
- Modify: `api/main.py` (`prod_app`), `agents/worker.py` (`main`), `mcp_servers/common.py` (server start)
- Test: `tests/db/test_roles.py`

**Interfaces:**
- Produces: `db.roles.assert_runtime_role(pool, group: str) -> None`, `group in ("app_runtime", "mcp_reader")`. Raises `RuntimeError` naming the problem when `current_user` is a superuser, has `rolcreaterole`/`rolcreatedb`, owns any table in schema `public`, is not a member of `group`, or (for `mcp_reader`) its `default_transaction_read_only` is not `on`. Called only when `APP_ENV` is `pilot` or `prod`.

- [ ] **Step 1: Failing tests** against `audit_test`, creating throwaway LOGIN roles with `scripts.provision_db_roles.provision(... password=...)` and connecting as them:

```python
def test_owner_refused(...):        # connect as the test superuser "audit" -> RuntimeError(match="superuser")
def test_app_runtime_member_ok(...):  # role in app_runtime -> no error
def test_wrong_group_refused(...):  # app_runtime member checked for mcp_reader -> RuntimeError(match="not a member of mcp_reader")
def test_reader_must_be_read_only(...):  # mcp_reader member with read-only reset -> RuntimeError(match="read only")
def test_prod_app_calls_the_check(...):  # monkeypatch assert_runtime_role to raise; prod_app() raises before create_app
```

- [ ] **Step 2: Run, see them fail.** **Step 3: Implement** (queries on `pg_roles`, `pg_auth_members` via `pg_has_role(current_user, group, 'MEMBER')`, `pg_tables.tableowner`, `current_setting('default_transaction_read_only')`). Drop the throwaway roles in a fixture finalizer. **Step 4: PASS.** **Step 5: Commit** `feat(db): services refuse to start under the wrong database role`.

### Task 5: Hosted service settings: tool servers, Foundry identity, health endpoints

**Files:**
- Modify: `mcp_servers/common.py` (`HOST`, key loading, health route), `agents/run_token.py`, `agents/providers.py` (`FoundryProvider`), `api/main.py` (health route)
- Test: `tests/mcp_servers/test_common.py`, `tests/agents/test_run_token.py`, `tests/agents/test_providers.py`, `tests/api/test_health.py` (new)

**Interfaces:**
- `MCP_BIND_HOST` env (default `127.0.0.1`; the image sets `0.0.0.0`).
- `agents.run_token.KEY_VAULT_KEY_NAME_ENV = "MCP_RUN_TOKEN_KEY_VAULT_KEY"` (`https://<vault>.vault.azure.net/keys/<name>`, unversioned).
- `agents.run_token.KeyVaultPublicKeys(key_url: str, credential, refresh_seconds: int = 600)`: callable mapping `kid -> public key`; `kid` is the versioned key id; holds every **enabled** P-256 version; `get(kid)` refreshes at most every `refresh_seconds`, and once immediately on an unknown `kid` (rate-limited to one refresh per 30 s).
- `public_keys_from_env()` returns `KeyVaultPublicKeys` when `MCP_RUN_TOKEN_KEY_VAULT_KEY` is set, else the existing JSON map. `verify()` accepts either (anything with `.get(kid)`).
- `FoundryProvider`: when `FOUNDRY_AUTH=entra`, builds `AnthropicFoundry(azure_ad_token_provider=get_bearer_token_provider(ManagedIdentityCredential(client_id=AZURE_CLIENT_ID), "https://cognitiveservices.azure.com/.default"), max_retries=...)`. Check the installed `anthropic` package's `AnthropicFoundry` signature in `.venv` before writing; if it names the parameter differently, use its name.
- Health: tool servers `GET /healthz` -> `200 {"status": "ok"}`; API `GET /healthz` -> `200 {"status": "ok"}`, no auth, no data, not audited, and not under `/docs`.

- [ ] **Step 1: Failing tests**

```python
def test_bind_host_from_env(monkeypatch): monkeypatch.setenv("MCP_BIND_HOST", "0.0.0.0"); assert make_uvicorn_server(srv, 9).config.host == "0.0.0.0"
def test_keyvault_keys_loads_enabled_versions_only(): # fake KeyClient: v1 enabled, v2 disabled -> keys == {v1_id}
def test_unknown_kid_triggers_one_refresh(): # v3 added after load; get(v3_id) refreshes once, returns key; second unknown within 30 s does not refresh
def test_foundry_entra_uses_token_provider(monkeypatch): # FOUNDRY_AUTH=entra; patched AnthropicFoundry receives azure_ad_token_provider, no api_key
def test_api_healthz_open_and_unaudited(client, audit): # GET /healthz -> 200 {"status":"ok"} without a token; audit row count unchanged
def test_mcp_healthz(...):  # tool server ASGI app GET /healthz -> 200
```

- [ ] **Step 2-4:** Run, implement (`azure.keyvault.keys.KeyClient.list_properties_of_key_versions` + `get_key(name, version)`, convert JWK `x`/`y` to `ec.EllipticCurvePublicKey`), PASS.
- [ ] **Step 5: Update `docs/runbooks/run-token-rotation.md`:** pilot steps no longer download a PEM; servers pick new versions up within 10 minutes; "disable the old version" replaces "remove the old public key". **Commit** `feat: tool servers read run-token keys from Key Vault; Foundry by managed identity; health routes`.

### Task 6: Pilot jobs: database bootstrap and synthetic load

**Files:**
- Create: `scripts/bootstrap_db.py`, `scripts/pilot_load.py`
- Test: `tests/scripts/test_bootstrap_db.py`, `tests/scripts/test_pilot_load.py`

**Interfaces:**
- `python -m scripts.bootstrap_db --url URL --principals JSON` where JSON is `[{"login": "id-saa-pilot-api", "object_id": "<guid>", "member_of": "app_runtime"}, ...]`: runs `db.migrate`, then `scripts.provision_db_roles.provision(..., entra_principal=object_id)` for each, then prints one line per principal. Idempotent. Refuses `member_of` outside `provision_db_roles.GROUPS`.
- `python -m scripts.pilot_load --url URL --users-json ENV_VAR_NAME --workdir DIR`: refuses to run when `src_*` already holds rows unless `--replace`; runs `scripts.synth` (seed fixed, writes attestation), `scripts.attest_synthetic`, `detection.run`, `db.load_inputs` (`--source "synthetic pilot"`, `--loaded-by system:pilot-loader`), `db.load_documents`, then seeds cases with `CaseStore.from_findings` assigned round-robin to the directory's auditors (reuse `api.main._assign_round_robin`; move it to `api/cases.py` if importing `api.main` would pull in app start-up). It calls the functions in-process, not subprocesses.
- Both run under `APP_ENV=pilot` and refuse `APP_ENV=dev`.

- [ ] **Step 1: Failing tests** (Postgres-backed, `audit_test`; for bootstrap use `password` provisioning through a test hook since `pgaadauth` is absent locally: `bootstrap(url, principals, provision=fake)` records calls)

```python
def test_bootstrap_migrates_then_provisions_each(...): # fake provision gets [("id-api","app_runtime"), ("id-ledger","mcp_reader")]; schema_migrations complete
def test_bootstrap_refuses_unknown_group(): # member_of "admin" -> SystemExit / ValueError
def test_pilot_load_seeds_cases_for_directory_auditors(...): # 2 auditors in directory -> every case assigned to one of them; latest_extract_id not None; documents loaded
def test_pilot_load_refuses_when_data_present(...): # second run without --replace -> SystemExit(match="already loaded")
def test_pilot_jobs_refuse_dev(monkeypatch): # APP_ENV=dev -> SystemExit
```

- [ ] **Steps 2-4:** run, implement, PASS. **Step 5: Commit** `feat(scripts): pilot database bootstrap and synthetic load jobs`.

### Task 7: Web: Content Security Policy, security headers, health route, standalone build

**Files:**
- Modify: `web/proxy.ts`, `web/next.config.ts`, `web/app/layout.tsx`, `web/components/theme-provider.tsx`
- Create: `web/app/healthz/route.ts`, `web/lib/csp.ts`, `web/lib/csp.test.ts`, `web/e2e/csp.spec.ts`
- Read first: `web/node_modules/next/dist/docs/` pages on Content Security Policy and `output: "standalone"`.

**Interfaces:**
- `lib/csp.ts`: `buildCsp(nonce: string, { dev }: { dev: boolean }) -> string`. Production value, exactly: `default-src 'self'; script-src 'self' 'nonce-<n>' 'strict-dynamic'; style-src 'self' 'nonce-<n>'; img-src 'self' blob: data:; font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self' https://login.microsoftonline.com; frame-ancestors 'none'; upgrade-insecure-requests`. Dev adds `'unsafe-eval'` to `script-src` and drops `upgrade-insecure-requests`. If Tailwind or a component needs inline `style=` attributes, add `'unsafe-inline'` to `style-src` only after the e2e run shows violations, and say so in the commit message.
- `proxy.ts` sets a fresh base64 nonce per request (16 random bytes), `Content-Security-Policy`, `Strict-Transport-Security: max-age=31536000; includeSubDomains` (non-dev only), `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `Permissions-Policy: camera=(), microphone=(), geolocation=()`, `Cross-Origin-Opener-Policy: same-origin`, in **every** environment (dev too, with the dev CSP), and forwards `x-nonce` to the request. The matcher keeps excluding `_next/static`, `_next/image`, `favicon.ico`, and now also `healthz`. The Auth.js refresh logic stays as it is.
- Layout reads `x-nonce` from `headers()` and passes it to `ThemeProvider` (next-themes `nonce` prop).
- `GET /healthz` -> `200 ok` text, no session, no API call.
- `next.config.ts`: `output: "standalone"`, `poweredByHeader: false`.

- [ ] **Step 1: Failing tests**: `csp.test.ts` pins the exact production string and the dev differences; `proxy.test.ts` gains "sets CSP with a fresh nonce on each request and x-nonce on the forwarded request" and "HSTS only outside dev"; `csp.spec.ts` (Playwright) collects `securitypolicyviolation` events and console CSP errors across `/`, `/cases`, a case page, the audit log and the theme toggle, and expects none.
- [ ] **Step 2: Run, see them fail.** **Step 3: Implement.**
- [ ] **Step 4:** `npm run lint && npm test && npm run build`, then the full e2e suite (it runs the dev server: dev CSP). Then run `csp.spec.ts` once against `next build && next start` with `APP_ENV=dev` set only for sign-in (document the command in the spec file's header comment); expect zero violations. PASS.
- [ ] **Step 5: Commit** `feat(web): nonce CSP and security headers on every response, health route, standalone build`.

### Task 8: Container images and the CI images job

**Files:**
- Create: `Dockerfile` (Python, multi-target), `web/Dockerfile`, `.dockerignore`, `web/.dockerignore`, `tests/images/test_images.sh`
- Modify: `.github/workflows/ci.yml` (new `images` job), `README.md` (one paragraph: images, how to build locally)

**Interfaces:**
- Python `Dockerfile`: `python:3.12-slim` pinned by digest; a `base` stage installs `pip install --no-cache-dir .` (no dev extras) as root, then `USER 10001:10001`, `WORKDIR /app`, `ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1`. Targets and their `CMD` (exec form):
  - `api`: `uvicorn api.main:prod_app --factory --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips=*`
  - `worker`: `python -m agents.worker --url $DATABASE_URL` (exec form via `sh -c` is not allowed; read `DATABASE_URL` in `agents.worker.main` when `--url` is omitted, and drop `--url` from the CMD)
  - `mcp-ledger`, `mcp-vendor`, `mcp-docs`: `python -m mcp_servers.<name> --port 8080`, `ENV MCP_BIND_HOST=0.0.0.0`
  - `jobs`: no default `CMD`; the Container Apps job supplies `python -m scripts.bootstrap_db ...` or `python -m scripts.pilot_load ...`
- `web/Dockerfile`: `node:24-slim` pinned by digest, `npm ci`, `npm run build`, runtime stage copies `.next/standalone`, `.next/static`, `public`; `USER 10001`; `CMD ["node", "server.js"]`; `ENV PORT=3000 HOSTNAME=0.0.0.0 NEXT_TELEMETRY_DISABLED=1`.
- Image names: `ghcr.io/godson90/data-analyst-<target>` (`api`, `worker`, `mcp-ledger`, `mcp-vendor`, `mcp-docs`, `jobs`, `web`).
- CI `images` job (all action references pinned to commit SHAs, as the rest of `ci.yml`): matrix over the seven targets; `docker/build-push-action` with `push: false` on pull requests and `push: true` on `main`; `permissions: contents: read, packages: write, id-token: write, attestations: write` on main only (split into two jobs if a PR job would otherwise get write permissions); Trivy (pinned version) on the built image failing on HIGH/CRITICAL with a fix available; CycloneDX SBOM from Trivy; on main, `actions/attest-build-provenance` and `actions/attest-sbom` on the pushed digest; job summary lists every `name@sha256:digest`.
- `tests/images/test_images.sh IMAGE`: asserts `docker run --rm --entrypoint id IMAGE -u` prints `10001`, and that no file under `/app` is writable by UID 10001 except `/tmp`. CI runs it for each target.

- [ ] **Step 1:** Write `tests/images/test_images.sh` and a pytest `tests/test_worker_url_env.py::test_worker_reads_database_url_when_url_omitted`. Run the pytest, see it fail.
- [ ] **Step 2:** Implement the worker change, the Dockerfiles and `.dockerignore` (exclude `.git`, `.venv`, `node_modules`, `out`, `.env*`, `*.pem`, `.claude`, `.playwright-mcp`, `tests`, `web/test-results`).
- [ ] **Step 3:** If Docker is available locally, `docker build --target api -t local/api .` and `tests/images/test_images.sh local/api`, and the same for `web`; otherwise rely on CI and say so in the report.
- [ ] **Step 4:** Add the `images` job; validate the workflow with `actionlint` if installed (`brew list actionlint` to check; do not install it).
- [ ] **Step 5: Commit** `build: non-root service images, scanned and attested in CI`.

### Task 9: CI infrastructure gates: pinned Bicep, PSRule, ARM property tests

**Files:**
- Modify: `.github/workflows/ci.yml` (`infra`, `iac-scan`), `.checkov.yaml`
- Create: `ps-rule.yaml`, `tests/infra/__init__.py`, `tests/infra/conftest.py`, `tests/infra/test_main_arm.py`

**Interfaces:**
- Bicep pin: run `gh release view -R Azure/bicep --json tagName -q .tagName` once, and use that tag in every `az bicep install --version <tag>` in `ci.yml`. Record the tag in the commit message.
- `tests/infra/conftest.py`: skips the whole package unless `RUN_INFRA_TESTS=1`; session fixture `arm()` runs `az bicep build --file infra/main.bicep --stdout` once and returns the parsed JSON; helper `resources(arm, type_) -> list[dict]` that walks nested deployments (`Microsoft.Resources/deployments` `properties.template.resources`).
- `test_main_arm.py` starts with the properties that hold today and that later tasks must keep: every `Microsoft.KeyVault/vaults`, `Microsoft.Storage/storageAccounts`, `Microsoft.DBforPostgreSQL/flexibleServers` has public network access `Disabled`; no NSG has an `Allow` rule from `Internet`. Tasks 10-15 add their assertions here.
- PSRule for Azure: `microsoft/ps-rule` action pinned to a SHA, module `PSRule.Rules.Azure`, input `infra/main.bicep` via `ps-rule.yaml` (`configuration: AZURE_BICEP_FILE_EXPANSION: true`, `AZURE_PARAMETER_FILE_EXPANSION: true`), baseline `Azure.GA_<latest>`, fails on any rule failure; exclusions each carry a dated reason in `ps-rule.yaml`, like `.checkov.yaml`. This covers the PostgreSQL flexible-server checks Checkov lacks.
- The `infra` job also runs `RUN_INFRA_TESTS=1 pytest -q tests/infra`.
- Revisit the two Checkov skips: CKV_AZURE_43 becomes unnecessary once names are fixed per environment in Task 16 (remove the skip then, not now); CKV_AZURE_36 stays with an updated dated reason unless Task 13 adds a service that needs the trusted-services bypass.

- [ ] **Step 1:** Write `test_main_arm.py` with the current-state assertions; run `RUN_INFRA_TESTS=1 ... tests/infra` locally (az 2.90 is installed): expect PASS (they hold today) and confirm the skip works without the variable.
- [ ] **Step 2:** Pin Bicep, add PSRule and the pytest step. Run PSRule locally only if `pwsh` exists; otherwise the first CI run shows its findings: fix real ones in the module (not by exclusion) in this task.
- [ ] **Step 3: Commit** `ci: pin Bicep, add PSRule for Azure and ARM property tests`.

## Part 2: Infrastructure (Bicep)

All infra tasks: run `az bicep build --file infra/main.bicep --stdout > /dev/null`, `az bicep lint --file infra/main.bicep`, and `RUN_INFRA_TESTS=1 ... tests/infra` before committing, and the Checkov command from `ci.yml` if `checkov` is installed in `.venv`. `main.bicep` moves to commercial Azure in Task 10: `location` allows `eastus`, `eastus2`, `centralus` plus the three `usgov*` regions; the header comment says Azure commercial pilot, synthetic data only, Azure Government target retained. Private DNS zone names already derive from `environment()` and need no change.

### Task 10: Hub network, peering, shared private DNS, spoke routing

**Files:**
- Create: `infra/modules/hub.bicep`
- Modify: `infra/modules/network.bicep` (becomes the spoke), `infra/main.bicep`, `tests/infra/test_main_arm.py`

**Interfaces:**
- `hub.bicep` params: `location`, `tags`, `name`, `addressPrefix = '10.10.0.0/16'`. Subnets: `AzureFirewallSubnet` (/26, `10.10.0.0/26`), `AzureFirewallManagementSubnet` (/26, `10.10.0.64/26`), `snet-appgw` (/24, `10.10.1.0/24`), `snet-ampls` (/27, `10.10.2.0/27`). Outputs: `vnetId`, `vnetName`, `firewallSubnetId`, `firewallMgmtSubnetId`, `appGwSubnetId`, `amplsSubnetId`.
- Private DNS zones move to the hub module output set and are linked to both VNets: the four existing zones plus the four Azure Monitor zones `privatelink.monitor.azure.com`, `privatelink.oms.opinsights.azure.com`, `privatelink.ods.opinsights.azure.com`, `privatelink.agentsvc.azure-automation.net` (AMPLS also uses the blob zone, which already exists). (The Container Apps environment's own zone is created in Task 14.)
- Spoke (`network.bicep`) keeps `10.20.0.0/16`; subnets: `snet-aca` (/23, `10.20.4.0/23`, delegated to `Microsoft.App/environments`), `snet-data` and `snet-pe` as today; `snet-app` is removed (nothing used it). A route table `rt-<base>-spoke` with `0.0.0.0/0 -> VirtualAppliance <firewallPrivateIp>` and `disableBgpRoutePropagation: true` is attached to `snet-aca` (param `firewallPrivateIp`, supplied by Task 11's output; until Task 11 lands, `main.bicep` passes the firewall subnet's first usable address `10.10.0.4`, which is what Azure assigns, and Task 11 replaces it with the real output).
- Bidirectional VNet peering (`allowForwardedTraffic: true`, no gateway transit).

- [ ] **Step 1:** Add failing assertions: hub and spoke VNets exist; peering both ways; `snet-aca` delegated and routed to the firewall; all eight zones linked to both VNets; every subnet except the four special hub subnets has an NSG.
- [ ] **Step 2:** Implement. **Step 3:** build, lint, tests PASS. **Step 4: Commit** `infra: hub VNet, peering, shared private DNS and spoke routing`.

### Task 11: Azure Firewall Basic and its egress policy

**Files:**
- Create: `infra/modules/firewall.bicep`
- Modify: `infra/main.bicep`, `tests/infra/test_main_arm.py`

**Interfaces:**
- Params: `location`, `tags`, `name`, `firewallSubnetId`, `mgmtSubnetId`, `workspaceId`, `foundryHost` (e.g. `myfoundry.services.ai.azure.com`, no scheme), `keyVaultHost`, `spokeAddressPrefix`. Outputs: `privateIp`, `firewallName`, `publicIpName`.
- Two Standard static public IPs (data + management), firewall `sku: { name: 'AZFW_VNet', tier: 'Basic' }`, a Basic firewall policy (`threatIntelMode: 'Alert'`, the only mode Basic offers).
- One application rule collection group, priority 200, collection `allow-egress` (Allow, priority 210), source `spokeAddressPrefix`, protocol `Https:443`, target FQDNs exactly the Global Constraints list plus `foundryHost`. No network rule collections. No `*` targets.
- Diagnostic settings to the workspace (resource-specific tables, `AZFWApplicationRule`, `AZFWNetworkRule`, `AZFWThreatIntel`).

- [ ] **Step 1:** Failing assertions: tier `Basic`; the FQDN set equals the expected set exactly (compare sets, so an added FQDN fails the test); no network rules; diagnostics present; the spoke route's next hop equals the firewall's private IP reference.
- [ ] **Steps 2-4:** implement, build/lint/tests PASS, **commit** `infra: Azure Firewall Basic with an FQDN allow-list for spoke egress`.

### Task 12: Monitoring: private link scope, private workspace, alerts, budget

**Files:**
- Modify: `infra/modules/monitor.bicep`, `infra/main.bicep`, `tests/infra/test_main_arm.py`
- Create: `infra/modules/alerts.bicep`

**Interfaces:**
- `monitor.bicep`: `publicNetworkAccessForIngestion: 'Disabled'`; `publicNetworkAccessForQuery` from param `queryAccess` (`'Disabled'` default, allowed `'Disabled'|'Enabled'`, RB5); AMPLS (`Microsoft.Insights/privateLinkScopes`, ingestion and query access mode `PrivateOnly`) scoped to the workspace, with a private endpoint in `snet-ampls` registered in the five monitor zones from Task 10. Remove the "post-ATO" comment.
- `alerts.bicep` params: `location`, `tags`, `workspaceId`, `alertEmail`, `budgetAmount = 1000`, `budgetStartDate` (first of the current month, `yyyy-MM-01`), `verifyIntervalSeconds`. Resources:
  - Action group `ag-<base>` emailing `alertEmail`.
  - Scheduled query rule "audit chain verification failed": `ContainerAppConsoleLogs | where ContainerAppName startswith "ca-<base>-worker" | extend e = parse_json(Log) | where e.event == "audit_verify" and e.ok == false`, every 5 min, severity 1.
  - Scheduled query rule "audit chain verification stale": no `audit_verify` event in `2 * verifyIntervalSeconds`, severity 2. (Log event contract: Task 2.)
  - Consumption budget on the resource group at `budgetAmount` with notifications at 80% and 100% actual and 100% forecast to `alertEmail`.
- Container Apps logs reach the workspace through the environment's diagnostic setting (Task 14 sets `appLogsConfiguration.destination: 'azure-monitor'`), so the table is `ContainerAppConsoleLogs` (resource-specific). Implementer: confirm the table name in the Microsoft Learn page for Container Apps log destinations before writing the queries.

- [ ] **Step 1:** Failing assertions: both public-access properties on the workspace are `Disabled` with the default parameter; AMPLS modes `PrivateOnly`; two scheduled query rules referencing `audit_verify`; one budget with three notifications.
- [ ] **Steps 2-4:** implement, PASS, **commit** `infra: private monitoring, audit-verification alerts and a cost budget`.

### Task 13: Identities, Key Vault contents, Postgres administrators, storage

**Files:**
- Create: `infra/modules/identities.bicep`, `infra/modules/secrets.bicep`
- Modify: `infra/modules/postgres.bicep`, `infra/modules/keyvault.bicep`, `infra/main.bicep`, `tests/infra/test_main_arm.py`

**Interfaces:**
- `identities.bicep`: user-assigned identities `id-<base>-{web,api,worker,mcp-ledger,mcp-vendor,mcp-docs,bootstrap,loader,appgw}`; outputs a map `name -> {id, principalId, clientId, name}`.
- `secrets.bicep` (all through ARM, which works with the vault's public access disabled):
  - Key `run-token` (`kty: 'EC'`, `curveName: 'P-256'`, `keyOps: ['sign','verify']`, rotation policy: notify 30 days before a 1-year expiry).
  - Secrets from `@secure()` params: `auth-secret` (web `AUTH_SECRET`), `entra-web-client-secret`, `tls-cert` (base64 PFX, `contentType: 'application/x-pkcs12'`).
  - Role assignments, each scoped to the single key or secret: worker `Key Vault Crypto User` on `run-token`; each MCP identity the custom role `Run-token public key reader` (`Microsoft.KeyVault/vaults/keys/read` only, RB2) on `run-token`; web `Key Vault Secrets User` on `auth-secret` and `entra-web-client-secret`; appgw `Key Vault Secrets User` on `tls-cert`. No vault-scope data role for any identity.
- `postgres.bicep`: Entra administrators become an array param; `main.bicep` passes the user's admin group and the bootstrap identity (`principalType: 'ServicePrincipal'`). Add `Microsoft.DBforPostgreSQL/flexibleServers/configurations` `require_secure_transport = on` and `azure.extensions` allow-list empty. Keep CMK optional.
- Storage: unchanged except the comment; the audit export job is out of scope for Plan B (no CKV_AZURE_36 change).

- [ ] **Step 1:** Failing assertions: nine identities; every Key Vault role assignment's scope is a key or secret, never the vault; the custom role's actions equal `["Microsoft.KeyVault/vaults/keys/read"]` with no data actions beyond `Microsoft.KeyVault/vaults/keys/read` (check where the role definition places it: `dataActions`); two Postgres Entra admins; `require_secure_transport` on; no secret value appears in compiled ARM outside a `securestring` parameter.
- [ ] **Steps 2-4:** implement, PASS, **commit** `infra: per-service identities, scoped Key Vault access and Postgres Entra admins`.

### Task 14: Container Apps environment, apps and jobs

**Files:**
- Create: `infra/modules/apps.bicep`
- Modify: `infra/main.bicep`, `tests/infra/test_main_arm.py`

**Interfaces:**
- Params: `location`, `tags`, `base`, `acaSubnetId`, `hubVnetId`, `spokeVnetId`, `workspaceId`, `identities` (Task 13 map), `images` (object `target -> 'ghcr.io/...@sha256:<64 hex>'`, validated by a `@description` and a test), `postgresHost`, `keyVaultUri`, `runTokenKeyUrl`, `entraTenantId`, `entraApiAudience`, `entraApiScope`, `entraWebClientId`, `publicHostName`, `userDirectoryJson`, `foundryResourceEndpoint`, `foundryDeployments` (the env vars `agents.config` reads; copy names from the README's Model provider section), `verifyIntervalSeconds`.
- Environment: workload profiles with only `Consumption`, `vnetConfiguration: { internal: true, infrastructureSubnetId: acaSubnetId }`, `peerTrafficConfiguration.encryption.enabled: true`, `appLogsConfiguration.destination: 'azure-monitor'` plus a diagnostic setting to the workspace. A private DNS zone named after the environment's `defaultDomain` with `*` and `@` A records to `staticIp`, linked to hub and spoke.
- Apps (`ca-<base>-<name>`), each with its own identity, `APP_ENV=pilot`, `AZURE_CLIENT_ID`, `DATABASE_ENTRA_AUTH=1`, `DATABASE_URL=postgresql://<identity name>@<postgresHost>/audit?sslmode=require`, liveness/readiness probes on `/healthz` where there is ingress, `minReplicas: 1`:
  - `web`: ingress `external: true` within the internal environment (reachable from the VNet only), port 3000; env `API_BASE_URL=https://ca-<base>-api.internal.<defaultDomain>`, `AUTH_URL=https://<publicHostName>`, `AUTH_TRUST_HOST=true`, Entra settings, secrets `auth-secret` and `entra-web-client-secret` as Key Vault references with the web identity.
  - `api`: ingress `external: false`, port 8000; env `ENTRA_TENANT_ID`, `ENTRA_API_AUDIENCE`, `WEB_ORIGIN=https://<publicHostName>`, `AUDIT_FULL_VERIFY_SECONDS`, `USER_DIRECTORY_JSON`.
  - `worker`: no ingress; env `AGENT_TOOLS=http`, `MCP_LEDGER_URL`/`MCP_VENDOR_URL`/`MCP_DOCS_URL` to the internal app URLs, `MCP_RUN_TOKEN_KEY_VAULT_KEY_ID` (versioned id output by Task 13), `MODEL_PROVIDER=foundry`, `FOUNDRY_AUTH=entra`, Foundry settings, `AUDIT_FULL_VERIFY_SECONDS`.
  - `mcp-ledger`, `mcp-vendor`, `mcp-docs`: ingress `external: false`, port 8080; env `MCP_RUN_TOKEN_KEY_VAULT_KEY=<runTokenKeyUrl>`.
  - No app sets any `DEV_*` variable or `MCP_RUN_TOKEN_SIGNING_KEY`.
- Jobs (`caj-<base>-<name>`, `triggerType: 'Manual'`, `replicaTimeout: 1800`, `replicaRetryLimit: 0`), image `jobs`: `bootstrap` (bootstrap identity, `python -m scripts.bootstrap_db --url ... --principals <json built in Bicep from the identities map: api and worker -> app_runtime; each mcp -> mcp_reader>`) and `pilot-load` (loader identity, a member of `app_runtime`; add it to the bootstrap principals list).
- Outputs: `environmentStaticIp`, `defaultDomain`, `webFqdn`.

- [ ] **Step 1:** Failing assertions: environment internal with peer encryption; only `web` has `external: true`; no env var name starts with `DEV_` and none is `MCP_RUN_TOKEN_SIGNING_KEY`; `AGENT_TOOLS` is `http`; every app image matches `^ghcr\.io/godson90/data-analyst-[a-z-]+@sha256:[0-9a-f]{64}$` (use a placeholder digest of 64 zeros in `main.parameters.pilot.json` for the build); every app and job uses a distinct identity; the bootstrap principals JSON maps the six logins to the right groups.
- [ ] **Steps 2-4:** implement, PASS, **commit** `infra: internal Container Apps environment with web, API, worker, tool servers and jobs`.

### Task 15: Application Gateway WAF_v2 (the only public ingress)

**Files:**
- Create: `infra/modules/appgw.bicep`
- Modify: `infra/main.bicep`, `tests/infra/test_main_arm.py`

**Interfaces:**
- Params: `location`, `tags`, `name`, `subnetId`, `identityId`, `tlsCertSecretUri` (unversioned secret id, so renewals are picked up), `publicHostName`, `backendFqdn` (`webFqdn` from Task 14), `workspaceId`, `dnsLabel`.
- Standard static public IP with `dnsSettings.domainNameLabel = dnsLabel` (the user's DNS record CNAMEs to it). `WAF_v2`, autoscale `minCapacity: 1`, `maxCapacity: 2`. WAF policy: `mode: 'Prevention'`, managed rule set `Microsoft_DefaultRuleSet` 2.1 (OWASP-based) plus `Microsoft_BotManagerRuleSet` 1.1, request body inspection on, `maxRequestBodySizeInKb: 128`, file upload limit 1 MB.
- Listeners: HTTPS 443 for `publicHostName` with the Key Vault certificate, minimum TLS policy `AppGwSslPolicy20220101S`; HTTP 80 that only redirects (301) to HTTPS. Backend pool `backendFqdn`, HTTPS 443, `pickHostNameFromBackendAddress: true`, probe `GET /healthz` expecting 200. Rewrite rule: set `X-Forwarded-Host` to `publicHostName`.
- Diagnostic settings (access, firewall logs) to the workspace.
- NSG on `snet-appgw` with the rules Application Gateway v2 requires (`GatewayManager` 65200-65535 inbound, `AzureLoadBalancer` inbound, internet 443 and 80 inbound) and nothing else inbound.

- [ ] **Step 1:** Failing assertions: SKU `WAF_v2`; WAF mode `Prevention`; DRS 2.1 present; port 80 listener has a redirect and no backend; the HTTPS listener's certificate references `tlsCertSecretUri`; the backend uses HTTPS; Application Gateway is the only resource in the compiled template with a public IP besides the firewall's two (assert the public IP count is 3 and their consumers).
- [ ] **Steps 2-4:** implement, PASS, **commit** `infra: Application Gateway WAF_v2 in prevention mode as the only public ingress`.

## Part 3: Deployment and documentation

### Task 16: Pilot parameters, deploy workflow, start/stop scripts

**Files:**
- Create: `infra/main.parameters.pilot.json`, `.github/workflows/deploy.yml`, `scripts/azure/pilot-stop.sh`, `scripts/azure/pilot-start.sh`, `tests/infra/test_deploy_workflow.py`
- Modify: `infra/main.bicep` (fixed names per environment; then remove the CKV_AZURE_43 skip if Checkov now resolves the name), `.checkov.yaml`

**Interfaces:**
- `main.parameters.pilot.json`: `location: eastus`, `env: pilot` (add `pilot` to `env`'s allowed values in `main.bicep`); `prefix: saa`; placeholders written as `REPLACE-...` for every user value (admin group object id, alert email, public host name, DNS label, Foundry host and endpoint, Entra ids). Secure values are not in the file; the workflow passes them.
- `deploy.yml`: `on: workflow_dispatch` only, with one input `ref` (default `main`). `permissions: id-token: write, contents: read, attestations: read`. Jobs:
  1. `plan`: checkout, `azure/login` (pinned SHA) with `client-id`/`tenant-id`/`subscription-id` from the `pilot` environment's variables (OIDC, no secret), resolve each image digest for the checked-out commit from GHCR (`docker buildx imagetools inspect ghcr.io/godson90/data-analyst-<t>:sha-<commit>` printing the digest; Task 8 must also tag `sha-<commit>`), `gh attestation verify oci://<image>@<digest> -R Godson90/data-analyst` for each, then `az deployment group what-if` with the pilot parameters, the image map and the secure values from environment secrets (`AUTH_SECRET`, `ENTRA_WEB_CLIENT_SECRET`, `TLS_CERT_PFX_BASE64`); upload the what-if output as an artifact and write it to the job summary.
  2. `deploy`: `needs: plan`, `environment: pilot` (the user configures required reviewers), same login, `az deployment group create` with the same inputs, then `az containerapp job start` for `bootstrap` and wait for it to succeed, then wait until every app's latest revision is `Running` and `curl -fsS https://<publicHostName>/healthz` returns 200 (retry up to 10 minutes).
  - The pilot load job is not started by the workflow; the runbook says when the user starts it.
- `pilot-stop.sh` / `pilot-start.sh RESOURCE_GROUP`: stop/start the Application Gateway (`az network application-gateway stop/start`) and deallocate/allocate the firewall (`az network firewall` ip-config dance as Microsoft documents for Basic with a management IP), with `set -euo pipefail`, a dry-run flag `--dry-run` that prints the commands, and a header saying the user runs it. Claude only writes these files.
- `test_deploy_workflow.py` (runs in the normal pytest suite, parses YAML with `yaml.safe_load`): only `workflow_dispatch`; the deploy job has `environment: pilot`; every `uses:` is pinned to a 40-hex SHA; no `secrets.` reference outside the two deployment steps; the workflow never runs `az deployment group create` in the `plan` job; `id-token: write` present and no `contents: write`.

- [ ] **Step 1:** Write the failing workflow test and run it. **Step 2:** Write the files. **Step 3:** `bash -n` both scripts and run them with `--dry-run` against a dummy group name (no Azure call happens in dry-run). **Step 4:** Infra build/lint/tests and the workflow test PASS. **Step 5: Commit** `deploy: pilot parameters, approval-gated OIDC deploy workflow, start/stop scripts`.

### Task 17: Documentation: deploy runbook, boundary, threat model, architecture

**Files:**
- Create: `docs/runbooks/pilot-deploy.md`
- Modify: `infra/README.md`, `docs/system-boundary.md`, `docs/threat-model.md`, `docs/architecture.md`, `docs/entra-app-registration.md` (pilot redirect URI), `README.md` (link to the runbook)

**Content to cover in `pilot-deploy.md`** (every step done by the user; say so at the top), in order:
1. Approve the monthly cost (spec 5.5 table, plus the budget the deployment creates) and pick the subscription and an empty resource group in `eastus` (RB8).
2. Entra app for GitHub OIDC: an app registration with a federated credential for `repo:Godson90/data-analyst:environment:pilot`, and roles on the resource group: `Contributor`, `Role Based Access Control Administrator` constrained to the roles this deployment assigns (`Key Vault Crypto User`, `Key Vault Secrets User`, the custom reader role). Give the exact `az` commands for the user to run.
3. GitHub environment `pilot`: required reviewers (the user), variables `AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID`, secrets `AUTH_SECRET` (`openssl rand -base64 32`), `ENTRA_WEB_CLIENT_SECRET`, `TLS_CERT_PFX_BASE64` (`base64 -i cert.pfx`; the PFX has no password or the runbook says how to set one).
4. Fill `infra/main.parameters.pilot.json` placeholders.
5. DNS: CNAME `<publicHostName>` to `<dnsLabel>.eastus.cloudapp.azure.com`.
6. Entra: add `https://<publicHostName>/api/auth/callback/microsoft-entra-id` to the web app registration; Conditional Access "Require MFA" already covers both apps.
7. Foundry: grant the worker identity `Cognitive Services User` on the Foundry resource (RB3); the command needs the identity's principal id from the deployment outputs, so this comes after the first deploy, before the first dossier.
8. Run the deploy workflow; review the what-if summary; approve.
9. Start the `pilot-load` job once; sign in as each pilot role and run the smoke checklist (case list loads, a dossier generates, export PDF downloads, audit log shows "chain verified", a tool call appears in the audit log, a firewall log shows a denied call to `example.com` from `az containerapp exec` on the worker if the user chooses to test egress).
10. Daily stop/start with the scripts; the cost of leaving it running.
11. Certificate renewal (replace the GitHub secret, re-run the workflow; Application Gateway picks up the new secret version within 4 hours), and the monitor query-access change record (RB5).
12. Tear-down: delete the resource group (note: Key Vault purge protection keeps the vault name reserved for 90 days).

Other documents: `system-boundary.md` moves "Planned pilot hosting" to built-not-deployed, adds the hub-and-spoke data flow (internet -> App Gateway WAF -> web -> API/worker -> tool servers -> Postgres; egress only via firewall to Entra, Foundry, image registries), and the control summary rows for SC-7, SC-8, AC-6, IA-2, AU-6, CM-7 with what implements each; `threat-model.md` adds threats: compromised image (RB1 mitigations), registry outside the boundary, firewall allow-list drift, certificate expiry, operator blind spot from private log query (RB5); `architecture.md` and `infra/README.md` describe each new module and say plainly that nothing has been deployed by Claude.

- [ ] **Step 1:** Write the documents. **Step 2:** Check every command in the runbook against the Bicep outputs and parameter names (grep each name). **Step 3: Commit** `docs: pilot deploy runbook, updated boundary, threat model and architecture`.

## Final verification

- [ ] Full pytest, ruff, web lint/test/build, e2e (alone, local dev server stopped), `RUN_INFRA_TESTS=1` infra tests, `az bicep build` and `az bicep lint`.
- [ ] Final whole-branch review on the most capable model, with this plan, the spec §5.5 and the Global Constraints as its lens.
- [ ] Update memory `phase-3a-carryovers` (Plan B done; what the user must do before the first deploy) and stop for the user: push and PR are their call; deployment is theirs alone.
