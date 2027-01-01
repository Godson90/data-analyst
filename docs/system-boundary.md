# System boundary, data flow and control summary (SSP-lite)

Status: Phase 3A, Plan A (foundation) and Plan B (hosted pilot, built, not deployed). Written for an authorisation reviewer (ATO, StateRAMP Moderate).
It covers what is built and tested today and says plainly what is not yet done. It is not a signed
System Security Plan.

Language rule used throughout: the system flags anomalies and potential exceptions that require
verification. It never alleges. Findings are not conclusions.

## 1. Scope and hosting

| Item | Position |
|---|---|
| Data | Synthetic only. No real contract, vendor, payment or personal data exists in any environment. |
| Current hosting | Local development, plus GitHub Actions CI. Nothing in `infra/` has ever been deployed. |
| Pilot hosting (Plan B): built, not deployed | Azure commercial (`eastus`), hub-and-spoke network, synthetic data only. The Bicep, the approval-gated deploy workflow and the stop/start scripts exist and are tested offline; the user deploys them (`docs/runbooks/pilot-deploy.md`). Claude has deployed nothing. No original invoice files are shown in the pilot (document viewing is dev-only); agents read extracted text from PostgreSQL. |
| Production target | Azure Government. Claude is not offered in Azure Government Foundry, so a model decision is needed before real data (see section 6). |
| Model | Claude through Microsoft Foundry (commercial, Data Zone Standard US), used from the dev machine on synthetic data. It is an external service, outside the authorisation boundary. |
| Standards | NIST SP 800-53 Rev 5 Moderate, StateRAMP Moderate, NIST SSDF, OWASP ASVS, OWASP Top 10 for LLM Applications, OWASP Agentic AI threats, NIST AI RMF and AI 600-1, GAGAS. |

Real data is blocked on the items in section 6. Nothing here authorises loading it.

## 2. Authorisation boundary

Inside the boundary (components this project builds and operates):

| Component | What it is | Code |
|---|---|---|
| Web | Next.js server. Server-side rendering and same-origin route handlers. It holds the user's session and the API token server-side only. | `web/` |
| API | FastAPI. Authenticates Entra ID tokens, enforces roles and per-case scope, writes the audit log. | `api/` |
| Worker | Runs agent jobs. Calls the model through the gateway, mints run tokens, writes `agent_steps`. | `agents/` |
| MCP servers | Read-only tool servers (ledger, vendor, docs). Verify run tokens with public keys only. | `mcp_servers/` |
| PostgreSQL | Cases, audit chain, source data, documents, agent records. Role-separated. | `db/`, `db/migrations/` |
| Key Vault | Holds the run-token signing key (the worker asks it to sign and never holds the private key) and the web session secret, the Entra web client secret and the TLS certificate. Public access disabled; private endpoint. | `agents/run_token.py` (client); `infra/modules/keyvault.bicep`, `infra/modules/secrets.bicep` |
| Storage | ADLS Gen2 with a time-based immutability policy for audit exports. | `infra/modules/storage.bicep` |
| Azure Monitor | Log Analytics for diagnostics and alerts, private ingestion and private query by default, behind a Private Link Scope. | `infra/modules/monitor.bicep`, `infra/modules/alerts.bicep` |
| Application Gateway (WAF_v2) | The only public ingress: TLS termination with the operator's certificate, OWASP rule set in Prevention mode. | `infra/modules/appgw.bicep` |
| Azure Firewall (Basic) | All spoke egress is routed here and allowed only to the FQDNs in section 3a. | `infra/modules/firewall.bicep` |
| Container Apps environment | Internal (no public endpoint) with peer-to-peer encryption; runs web, API, worker, tool servers and two manual jobs, each under its own managed identity. | `infra/modules/apps.bicep` |
| Container images | One per service, non-root, built and scanned in CI with SBOM and build provenance attested, pulled from GitHub Container Registry by digest. The registry is outside the boundary (see TM-12). | `.github/workflows/ci.yml`, `.github/workflows/deploy.yml` |

Outside the boundary (external services the system depends on):

| Service | Why it is outside | Control at the edge |
|---|---|---|
| Microsoft Entra ID | Identity provider run by Microsoft. | Token validation: issuer, audience, expiry, signature (JWKS), `amr` contains `mfa`. |
| Foundry model endpoint | Model host run by Microsoft and Anthropic. | Gateway: kill switch, token budgets, daily cap, one audit record per attempt, masked inputs. Egress to its host is the only model path through the pilot firewall; the worker authenticates with its managed identity (`Cognitive Services User`), no key is stored. |
| User's browser | Not a managed device. | The browser never receives the API token, a refresh token or a signing key. |
| GitHub Actions | Build, scan and deploy service. | SHA-pinned actions, no stored cloud credentials (OIDC federation, separate read-only plan identity and deploy identity), manual approval before any change. CI calls no real model or Azure service. |
| GitHub Container Registry (`ghcr.io`) | Image host run by GitHub. The images are public packages of the public repository: they hold only code that is already public, never a secret or data. | Deployed by `sha256` digest only; the deploy workflow runs `gh attestation verify` on every digest (signer workflow `ci.yml`, source commit) before deploying. |

## 3. Data-flow diagram

Trust boundaries are drawn as subgraphs. Solid arrows are data flows; labels name the control at the crossing.
All data in the Postgres and storage nodes is synthetic.

```mermaid
flowchart LR
  subgraph TB_USER["Trust boundary 1: user device (untrusted)"]
    BROWSER["User browser<br/>auditor, supervisor, qa, data_steward, admin, oversight"]
  end

  subgraph TB_EDGE["Trust boundary 2: edge (App Gateway WAF in the hub; built, not deployed)"]
    EDGE["Public ingress<br/>TLS, WAF Prevention mode"]
  end

  subgraph AZ["Authorisation boundary: Azure commercial for dev and pilot, Azure Government for production"]
    subgraph TB_WEB["Trust boundary 3: web tier"]
      WEB["web: Next.js server<br/>session cookie, token held server-side"]
    end
    subgraph TB_APP["Trust boundary 4: application tier"]
      API["API: FastAPI<br/>roles, case scope, audit chain"]
      WORKER["worker: agents and gateway<br/>kill switch, budgets, run-token minting"]
    end
    subgraph TB_TOOLS["Trust boundary 5: tool tier, read-only"]
      MCP["MCP servers: ledger, vendor, docs<br/>verify run token, mcp_reader login"]
    end
    subgraph TB_DATA["Trust boundary 6: data tier, synthetic data only"]
      PG[("PostgreSQL<br/>app_runtime: DML, no DDL<br/>mcp_reader: SELECT only")]
      STORE[("Storage<br/>immutable audit exports")]
    end
    subgraph TB_SEC["Trust boundary 7: security services"]
      KV["Key Vault<br/>run-token signing key"]
      MON["Azure Monitor<br/>private link, built, not deployed"]
    end
  end

  subgraph TB_EXT["Trust boundary 8: external services (outside the boundary)"]
    ENTRA["Entra ID<br/>sign-in, MFA, app roles"]
    FOUNDRY["Foundry model endpoint<br/>external service, commercial"]
  end

  BROWSER -->|"HTTPS"| EDGE --> WEB
  BROWSER -. "OIDC sign-in with MFA" .-> ENTRA
  WEB -->|"bearer Entra token, server to server"| API
  WEB -. "code exchange, refresh" .-> ENTRA
  API -.->|"JWKS: issuer, audience, mfa"| ENTRA
  API -->|"app_runtime login: cases and audit in one transaction"| PG
  API -->|"enqueue dossier job"| PG
  WORKER -->|"claim job, write agent_steps and audit"| PG
  WORKER -->|"sign run token"| KV
  WORKER -->|"masked prompts only, via gateway"| FOUNDRY
  WORKER -->|"HTTP tool call with run token"| MCP
  MCP -->|"mcp_reader login, read-only session"| PG
  API -. "Planned (Plan C): export audit records" .-> STORE
  API -. "Built, not deployed: diagnostics" .-> MON
  WORKER -. "Built, not deployed: diagnostics" .-> MON
  KV -. "Built, not deployed: diagnostics" .-> MON
```

Notes on the diagram:

- Dashed lines to Azure Monitor are "built, not deployed": the Bicep sends Key Vault, storage, PostgreSQL, firewall,
  Application Gateway and Container Apps diagnostics to the workspace over the private link scope, and defines two alert rules and a
  budget, but nothing has been deployed. The dashed line to storage is not built: `db/export_audit.py` is a manual command-line
  tool that writes a local JSONL file (the per-case export bundle goes to the user, not to storage). Dashed lines to Entra ID are
  real flows (sign-in and key retrieval), drawn dashed only because they are control-plane exchanges.
- The hub-and-spoke network that carries these flows is drawn in section 3a. It is defined in `infra/` and has never been deployed.
- The Foundry endpoint and Entra ID are drawn outside the boundary on purpose. A model call leaves the boundary; a
  prompt carries only masked, synthetic content (section 4).
- Developer machines run the same code with dev tokens (`APP_ENV=dev`); `prod_app()` refuses that mode.

## 3a. Pilot network and data flow (built, not deployed)

Internet to Application Gateway WAF (the only public ingress), then web, then API and worker, then the tool servers, then PostgreSQL.
Egress leaves only through the firewall, to the allow-listed hosts. Nothing on this diagram has been deployed.

```mermaid
flowchart LR
  USER["User browser"] -->|"HTTPS 443, WAF Prevention mode"| AGW
  subgraph HUB["Hub VNet 10.10.0.0/16"]
    AGW["Application Gateway WAF_v2<br/>TLS terminated, cert from Key Vault"]
    FW["Azure Firewall Basic<br/>application rules only"]
    AMPLS["Azure Monitor Private Link Scope"]
    DNS["Shared private DNS zones"]
  end
  subgraph SPOKE["Spoke VNet 10.20.0.0/16 (UDR 0.0.0.0/0 to the firewall)"]
    subgraph CAE["Internal Container Apps environment (no public endpoint, peer-to-peer TLS)"]
      WEB["web"] --> API["api"]
      WEB --> WORKERQ["worker"]
      API --> PGC
      WORKERQ --> PGC
      WORKERQ --> MCP["mcp-ledger, mcp-vendor, mcp-docs"]
      MCP --> PGC
    end
    PGC["Postgres (private endpoint)"]
    KVPE["Key Vault (private endpoint)"]
    STPE["Storage (private endpoint)"]
  end
  AGW -->|"HTTPS to web only"| WEB
  AGW -. "managed identity reads tls-cert" .-> KVPE
  WORKERQ -. "sign run token" .-> KVPE
  MCP -. "read public key" .-> KVPE
  CAE -->|"all egress (UDR)"| FW
  FW -->|"allowed FQDNs only"| ENTRA2["Entra ID hosts"]
  FW -->|"allowed FQDN"| FOUNDRY2["Foundry model host (from foundryResourceEndpoint)"]
  FW -->|"allowed FQDNs"| REG["ghcr.io, mcr.microsoft.com and their content hosts"]
  FW -->|"allowed FQDNs"| PLAT["Container Apps platform hosts"]
  CAE -. "diagnostics, private" .-> AMPLS
```

Only `web` is reachable from Application Gateway; `api`, `worker` and the tool servers have internal-only ingress or none. The firewall
rule set is exactly: the Foundry host; `login.microsoftonline.com`, `*.login.microsoftonline.com`, `*.login.microsoft.com`,
`login.microsoft.com`, `*.identity.azure.net`; `ghcr.io`, `pkg-containers.githubusercontent.com`, `mcr.microsoft.com`,
`*.data.mcr.microsoft.com`; `packages.aks.azure.com`, `acs-mirror.azureedge.net`. Key Vault, storage and PostgreSQL are reached by
private endpoint and need no firewall rule. There is no Bastion and no jump box; operators deploy through the pipeline and see the
system through alert email (the monitor workspace is private-only; see TM-13).

## 4. Data classification

| Class | Examples | Where it lives | Handling |
|---|---|---|---|
| Synthetic source data | Payments, vendors, employees, exclusions, invoices (PDF) | PostgreSQL `src_*`, `documents`, `document_pages` | Generated by `scripts/synth.py`. Loading is refused without a passing synthetic-data attestation (S3). |
| Sensitive fields (synthetic) | Vendor bank and remittance numbers, tax ids | Same tables | Shown to the last 4 digits in every API response, export, prompt, log and `agent_steps` row (S9). Never sent to the model unmasked. |
| Case and audit records | Cases, dispositions, reasons, review notes, audit chain | PostgreSQL | Audit log is append-only and hash-chained. Tokens, headers and secrets are never written to it. |
| AI-drafted text | Dossier claims, workpaper drafts | PostgreSQL, exports | Labelled "AI-drafted, verify before relying" everywhere, including exports. Unsupported claims are labelled. |
| Model traffic | Prompts and responses | `agent_steps` (hashes in audit) | Masked before the call. Retention and customer-managed key for `agent_steps` are open items (section 6). |
| Secrets and keys | Run-token signing key, Entra client secret, web session secret, TLS certificate. No database passwords: services use managed-identity access tokens (Entra-only PostgreSQL). | Key Vault (private endpoint); GitHub environment `pilot` secrets as the deploy-time source | In the pilot the worker asks Key Vault to sign; no app holds the private key. Each identity is limited to its own key or secrets. No Foundry key exists: the worker authenticates with its managed identity. |
| Real data | none | not present | Out of scope for Plan A (section 6). |

## 5. SSP-lite control summary

How to read: **Spec** is the item in the Phase 3A design (`docs/superpowers/specs/2026-12-27-phase-3a-foundation-and-contracts-design.md`,
section 5.1 for A1 to A8, 5.2 for S1 to S9, 5.3 for T1 to T9). **Evidence** names a test that was opened and confirmed to exist at
commit time; every test path is relative to the repo root. Test names are cited as `file::test`; for web tests the file is
followed by the quoted title.

Status values: Implemented; Implemented, not yet exercised live; Partial; Planned (Plan B or Plan C).
"Exercised live" means run against a real Azure or Entra service, which nothing here has been.

### 5.1 Phase-2-deferred items and pre-pilot requirements

| Ref | NIST 800-53 | Control | Implemented in | Evidence | Status |
|---|---|---|---|---|---|
| A1 | AC-6, AC-6(10), AC-3, CM-7 | Tool servers use a separate read-only database login. NOLOGIN `mcp_reader` has SELECT on source data, documents and the case `finding` column only. Sessions are read-only. | `db/migrations/0012_db_roles.sql`, `mcp_servers/common.py`, `mcp_servers/scope.py`, `scripts/provision_db_roles.py` | `tests/db/test_roles.py::test_mcp_reader_holds_no_write_or_create_privilege`; `tests/db/test_roles.py::test_mcp_reader_session_is_read_only_by_default`; `tests/mcp_servers/test_scope.py::test_mcp_dsn_requires_url_and_forces_read_only` | Implemented. In the pilot each tool server logs in with its own managed-identity token (no password), built not deployed. `mcp_reader` can read every `documents` column including `remit_*` (see R-4 in the threat model). |
| A2 | AU-2, AU-3, AU-12, SI-11 | Every model and tool attempt, success or failure, leaves one `agent_steps` row and one audit record, written in its own transaction so it survives the caller's rollback. | `agents/gateway.py`, `db/migrations/0013_agent_attempts.sql` | `tests/agents/test_gateway.py::test_provider_failures_are_recorded`; `tests/agents/test_gateway.py::test_denial_survives_caller_rollback`; `tests/agents/test_gateway.py::test_budget_denial_recorded_without_content`; `tests/agents/test_gateway.py::test_tool_failures_recorded` | Implemented |
| A3 | IA-5, IA-9, SC-23, AC-12 | Asymmetric ES256 run tokens carrying case, run, role, tools and a token id. TTL default 900 s, hard maximum 3600 s. The worker signs; tool servers verify with public keys and refuse a finished run, an unlisted tool, an unknown key or a private key in their environment. | `agents/run_token.py`, `mcp_servers/common.py`, `scripts/run_token_keys.py`, `docs/runbooks/run-token-rotation.md` | `tests/agents/test_run_token.py::test_hs256_with_public_key_as_secret_rejected`; `tests/agents/test_run_token.py::test_ttl_config_bounds`; `tests/agents/test_run_token.py::test_key_vault_signer_produces_tokens_verify_accepts`; `tests/mcp_servers/test_http.py::test_finished_or_unknown_run_is_refused`; `tests/mcp_servers/test_http.py::test_tool_server_refuses_a_private_key` | Implemented, not yet exercised live. The Key Vault signer is tested against a fake; the pilot template grants the worker `Key Vault Crypto User` on the key, built not deployed. |
| A4 | CM-2, CM-6, CM-7, SA-8, IA-2 | `prod_app()` fails closed: refuses `APP_ENV=dev`, any `DEV_*` variable, a missing setting (including `WEB_ORIGIN`), pending migrations and no data extract. Never migrates or seeds. Requires `mfa` in `amr`. OpenAPI and docs endpoints are disabled. | `api/main.py` (`prod_app`, `_PROD_REQUIRED`) | `tests/api/test_prod_app.py::test_refuses_non_prod_app_env`; `tests/api/test_prod_app.py::test_refuses_dev_variable`; `tests/api/test_prod_app.py::test_refuses_missing_variable`; `tests/api/test_prod_app.py::test_refuses_pending_migrations`; `tests/api/test_prod_app.py::test_happy_path_enforces_mfa_and_writes_nothing_on_startup` | Partial. Fail-closed startup is done. The docs endpoints are disabled in code (`api/main.py`, `docs_url=None`) with no dedicated test. In the pilot template the secrets come from Key Vault references under the web identity and the services have a non-root image and a separate migration job (built, not deployed; see section 5.5). |
| A5 | AU-9, AU-6, SI-7 | One verification-staleness setting, `AUDIT_FULL_VERIFY_SECONDS`, read through one function. The API reports "unverified" when it is missing or the worker's last run used a different value. A bad result is sticky. | `common/settings.py`, `api/audit.py`, `db/verify_audit.py`, `agents/worker.py`, `db/migrations/0007_audit_verify_status.sql`, `db/migrations/0011_verify_interval.sql` | `tests/api/test_audit.py::test_status_unverified_when_worker_interval_differs`; `tests/api/test_audit.py::test_status_unverified_when_setting_missing`; `tests/api/test_audit.py::test_bad_result_is_sticky_without_rescanning`; `tests/test_settings.py::test_audit_verify_seconds_missing` | Partial. The status logic is done. The Azure Monitor alerts on failed and stale verification are defined in `infra/modules/alerts.bicep` (built, not deployed; `tests/infra/test_main_arm.py::test_alert_rule_details`). |
| A6 | SI-10, AU-3 | Reason text: 1 to 2000 characters after trimming, NUL, C0/C1, bidi and zero-width characters rejected, blank-looking text rejected, stored exactly as entered and hashed into the audit chain. A reason is required on every state change. | `api/text.py`, `api/main.py`, `api/review.py` | `tests/api/test_text.py::test_validate_reason_rejects`; `tests/api/test_text.py::test_disposition_stores_reason_byte_for_byte`; `tests/api/test_text.py::test_referral_reason_recorded_with_hash`; `tests/api/test_text.py::test_disposition_rejects_bad_reason_422` | Implemented |
| A7 | SI-10, SC-18 | Citation chips are built only from verified source ids, escaped, with no model text in attributes or URLs. | `web/components/case/dossier-panel.tsx` | `web/components/case/dossier-panel.test.tsx` "chips built from hostile citation fields show safe text and carry no payload in any attribute"; `web/e2e/hostile-labels.spec.ts` "hostile citation fields render as safe chip text with no payload in any attribute" | Implemented. The Playwright test is local only (not run in CI). |
| A8 | AU-9, AU-12, SC-5 | The `audit_head` lock is taken as late as possible, with statement and lock timeouts. Audit and change commit atomically; a failed audit write rolls back the change. | `api/cases.py`, `api/audit.py`, `db/tx.py` | `tests/api/test_authz_race.py::test_mutation_of_another_case_does_not_wait_for_a_slow_one`; `tests/api/test_authz_race.py::test_lock_wait_timeout_is_500_and_changes_nothing`; `tests/api/test_authz_race.py::test_audit_write_failing_after_apply_rolls_back_everything`; `tests/api/test_audit.py::test_concurrent_appends_from_separate_pools_are_gap_free` | Implemented. A local load test (Task 7) measured p95 15 ms with 0 failures; it is not committed as a document. |
| S1 | IA-2, IA-2(1), AC-2, AC-12 | Entra ID sign-in with MFA. The API verifies issuer, audience, expiry and signature against the JWKS and refuses a token without `mfa` in `amr`. Roles come from Entra app roles. The web app keeps the access and refresh tokens server-side, encrypted in the session cookie, and strips them from `/api/auth/session`. | `api/auth.py`, `web/auth.ts`, `web/lib/entra-token.ts`, `web/lib/session.ts`, `web/proxy.ts`, `docs/entra-app-registration.md` | `tests/api/test_auth.py::test_mfa_required_rejects_without_mfa_amr`; `tests/api/test_auth.py::test_wrong_audience_401`; `tests/api/test_auth.py::test_app_only_token_rejected`; `web/lib/entra-token.test.ts` "session callback output (served by GET and POST /api/auth/session) has no token fields"; `web/lib/session.test.ts` "outside dev, ignores the cookie, DEV_TOKENS and DEV_BEARER_TOKEN" | Implemented, not yet exercised live. The app registrations and the Conditional Access policy are waiting on the tenant owner. Every test mocks Entra. `next-auth` is a pinned beta (5.0.0-beta.32). |
| S2 | SA-11, SA-15, RA-5, SR-4 | CI gates: CycloneDX SBOM for Python and web; Checkov on compiled ARM for every module plus Bicep source, failing on any finding or parse error; actions pinned to commit SHAs; CodeQL, gitleaks, pip-audit and Bicep lint. | `.github/workflows/ci.yml` (jobs `sbom`, `iac-scan`, `secrets`, `codeql`, `infra`), `.github/scripts/checkov_gate.py`, `.checkov.yaml` | No unit test. The evidence is the workflow itself; the `sbom` and `iac-scan` jobs ran locally in part (ARM compile and scan) but have not run on GitHub. | Implemented, not yet exercised live: the CI jobs have never run on GitHub. Checkov has no PostgreSQL flexible-server checks, so `postgres.bicep` is parsed but nothing is asserted about it. Two checks are skipped by name with reasons (`CKV_AZURE_36`, `CKV_AZURE_43`). |
| S3 | SI-12, PM-25, SA-3 | Synthetic-data attestation: a generator manifest (seed, version, row counts, SHA-256 of every file) and a scan for Luhn-valid card numbers, SSN patterns and names outside the generator's pools. The loader refuses data without a passing attestation whose hashes still match. The scan runs in CI and at load. | `common/attestation.py`, `scripts/attest_synthetic.py`, `scripts/synth.py`, `db/load_inputs.py`, `db/load_documents.py`, `db/migrations/0018_extract_attestation.sql` | `tests/scripts/test_attest_synthetic.py::test_fails_on_luhn_valid_number`; `tests/scripts/test_attest_synthetic.py::test_fails_on_ssn`; `tests/scripts/test_attest_synthetic.py::test_loader_refuses_without_attestation`; `tests/scripts/test_attest_synthetic.py::test_loader_refuses_files_changed_after_attestation`; `tests/db/test_documents.py::test_load_refuses_without_attestation` | Implemented. The name check compares against the generator's pools; it is not a real-name detector. Attestation is a control against accidents, not against a malicious operator (see TM-8 in the threat model). |
| S4 | AC-3, SI-4, CM-5 | Model kill switch: a runtime setting read on every gateway call, changeable by an admin without a redeploy, requiring a reason, audited. Each blocked attempt is recorded. `mcp_reader` cannot read it. | `agents/kill_switch.py`, `agents/gateway.py`, `api/settings_api.py`, `db/migrations/0014_runtime_settings.sql` | `tests/agents/test_kill_switch.py::test_disabled_blocks_next_call_with_one_kill_switch_row`; `tests/agents/test_kill_switch.py::test_set_writes_audit_record_and_validates_reason`; `tests/agents/test_kill_switch.py::test_mcp_reader_has_no_access`; `tests/api/test_settings_api.py::test_others_cannot_post`; `tests/agents/test_pipeline.py::test_kill_switch_fails_run_cleanly_without_retry` | Implemented |
| S5 | SC-7, SC-7(5), AC-4 | Azure Monitor private link; public ingestion and query disabled. | `infra/modules/monitor.bicep` | `tests/infra/test_main_arm.py::test_workspace_is_private_and_query_access_is_a_parameter`; `tests/infra/test_main_arm.py::test_ampls_is_private_only_with_an_endpoint_in_the_ampls_subnet` (run with `RUN_INFRA_TESTS=1`). | Built, not deployed. Public ingestion is disabled; public query is disabled unless the `monitorQueryAccess` parameter is changed under a change record. |
| S6 | PL-2, RA-3, SA-8 | System boundary, data-flow diagram, threat model and SSP-lite summary. | `docs/system-boundary.md`, `docs/threat-model.md` | This document. The contract-agent, contract tool-server and contract-document sections are placeholders. | Implemented for Plan A scope. Contract sections Planned (Plan C). |
| S7 | SI-10, SI-3 (AI-specific) | Injection suite for contracts: injected instructions, fake approval language, instructions to suppress a flag, in contract PDFs and change-order text. | Baseline for invoices: `tests/evals/test_redteam.py`, `agents/grounding.py` | Baseline only: `tests/evals/test_redteam.py::test_real_gullible_run_guards_hold_end_to_end`; `tests/agents/test_grounding.py::test_critic_cannot_promote_unchecked_claim` | Planned (Plan C) for contracts. The Phase 2 invoice suite exists. |
| S8 | SI-3, SI-10, SC-18, AU-3 | Document intake: `.pdf` only, 10 MB limit, path confined to the documents directory, strict fail-closed PDF allowlist with no external fetches or active content, SHA-256 of every loaded document in the audit log, documents tied to the attestation. A second parser (pypdf) cross-checks the strict parser. | `db/pdf_intake.py`, `db/documents.py`, `db/load_documents.py` | `tests/db/test_documents.py::test_each_refused_pdf_action_is_refused`; `tests/db/test_documents.py::test_oversize_document_refused_and_limit_is_ten_mb`; `tests/db/test_documents.py::test_one_document_loaded_audit_record_per_document_with_sha_only`; `tests/db/test_documents.py::test_evasion_filter_chain_refused`; `tests/db/test_documents.py::test_hidden_startxref_inside_a_stream_is_refused`; `tests/db/test_documents.py::test_reader_view_refuses_an_object_the_parser_did_not_parse` | Implemented for synthetic documents, with a known cost: XRef streams with predictors are refused, rule (c) refuses real PDFs whose text contains `xref` or `trailer`, and files without `startxref` are refused. Real PDFs will need a tolerance review in Plan C. No malware scanning (not needed for generated files; required before real uploads, section 6). |
| S9 | SC-28, SI-12, AC-3, AU-3 | Vendor bank and remittance numbers masked to the last 4 digits in documents, prompts, logs, `agent_steps` and exports. | `common/masking.py`, `api/export.py`, `db/documents.py`, `agents/gateway.py` | `tests/agents/test_masking_scan.py::test_no_unmasked_bank_number_in_agent_steps`; `tests/agents/test_masking_scan.py::test_no_unmasked_bank_number_in_any_tool_result`; `tests/api/test_export.py::test_no_unmasked_bank_number_anywhere`; `tests/db/test_documents.py::test_no_sensitive_value_in_any_page_text` | Implemented. Masked excerpt records in the export cannot be re-hashed from the file alone (R-9 in the threat model). |

### 5.2 Traceability controls (spec 5.3)

| Ref | Control | Implemented in | Evidence | Status |
|---|---|---|---|---|
| T1 | Every load records an extract (source, as-of date, row counts, control totals, input hashes, tie-out). Flags reference it. | `db/load_inputs.py`, `db/source.py`, `db/migrations/0015_traceability.sql` | `tests/db/test_source.py::test_load_writes_extract_and_audit_record`; `tests/db/test_source.py::test_row_removed_and_hash_resigned_is_refused_for_tie_out` | Implemented |
| T2 | Each flag stores rule id, version, parameters and threshold version. | `detection/rules/*.py`, `api/main.py`, `db/migrations/0015_traceability.sql` | `tests/api/test_cases_api.py::test_case_detail_returns_extract_and_rule_parameters` | Implemented |
| T3 | Each run records agent-graph version, prompt hashes and model deployment. | `agents/pipeline.py` (`provenance`), `api/main.py`, `api/dossier.py`, `agents/prompts/` | `tests/api/test_dossier_api.py::test_request_run_records_provenance_and_dossier_returns_it` | Implemented. Provenance is computed in the API process at request time (R-8 in the threat model). |
| T4 | Claim verification (agree, disagree, could not trace) with note, verifier and time, audited. | `api/review.py`, `db/migrations/0016_review.sql` | `tests/api/test_review_api.py::test_each_verdict_stored_and_audited`; `tests/api/test_review_api.py::test_verification_role_matrix` | Implemented |
| T5 | Auditor workpaper text stored separately from the immutable AI draft, with diff. | `api/review.py` | `tests/api/test_review_api.py::test_workpaper_versions_diff_and_draft_untouched`; `tests/db/test_roles.py::test_review_tables_append_only_for_app_runtime` | Implemented |
| T6 | Supervisor review notes with resolution; every note resolved before referral. | `api/review.py`, `db/migrations/0017_review_referral.sql` | `tests/api/test_referral_api.py::test_unresolved_review_note_blocks_referral`; `tests/api/test_referral_api.py::test_review_note_resolution_rules` | Implemented. The database does not itself enforce resolve-once on a note (R-6 in the threat model). |
| T7 | Independence statement per case and user before working a case; parties named for vendor-employee flags. | `api/review.py`, `api/main.py` | `tests/api/test_referral_api.py::test_independence_gate_on_disposition`; `tests/api/test_referral_api.py::test_vend_emp_needs_parties_checked`; `tests/db/test_roles.py::test_referral_and_independence_tables_append_only_for_app_runtime` | Implemented |
| T8 | Per-case export bundle: PDF and Markdown workpaper, review records, evidence index, hash manifest, audit-chain excerpt with its verification result, export audited. | `api/export.py`, `db/export_audit.py` | `tests/api/test_export.py::test_bundle_lists_exactly_these_files_and_manifest_hashes_match`; `tests/api/test_export.py::test_export_audited_once_with_manifest_hash`; `tests/api/test_export.py::test_audit_excerpt_all_actions_on_case_in_order` | Implemented |
| T9 | Unsupported claims labelled in every view and export; AI-drafted label kept. | `api/export.py`, `web/components/case/dossier-panel.tsx`, `web/components/case/workpaper-editor.tsx` | `tests/api/test_export.py::test_unsupported_and_removed_claims_shown_with_label_and_reason`; `tests/api/test_export.py::test_label_survives_edit_that_deletes_label_text`; `web/components/case/dossier-panel.test.tsx` "labels the AI draft it copies and downloads" | Implemented |

### 5.3 Baseline controls carried from Phase 2 (still relied on)

| Control | Implemented in | Evidence | Status |
|---|---|---|---|
| Hash-chained, append-only audit log; tamper, reorder and truncation detection | `api/audit.py`, `db/migrations/0006_audit_append_only.sql` | `tests/api/test_audit.py::test_edit_delete_reorder_detected`; `tests/api/test_audit.py::test_audit_log_rejects_update_and_delete`; `tests/db/test_verify_audit.py::test_tampered_row_sets_status_bad_and_api_verify_reports_it` | Implemented. Truncation is detectable only against an external anchor, which does not exist yet (section 6). |
| Per-case authorisation: an auditor sees and acts only on assigned cases; oversight and qa are read-only; checked on the locked row | `api/cases.py`, `api/main.py` | `tests/api/test_cases_api.py::test_auditor_sees_only_assigned`; `tests/api/test_cases_api.py::test_oversight_is_read_only_403`; `tests/api/test_authz_race.py::test_disposition_after_reassignment_race_is_denied` | Implemented |
| Referral needs two distinct supervisors, neither the confirming auditor nor anyone who recorded a claim verification | `api/cases.py`, `api/review.py` | `tests/api/test_referral_api.py::test_two_distinct_supervisors_reach_referral_approved`; `tests/api/test_referral_api.py::test_confirmer_may_not_approve`; `tests/api/test_referral_api.py::test_claim_verifier_may_not_approve` | Implemented |
| Non-accusatory language guard in detection and drafts | `detection/language.py`, `agents/grounding.py` | `tests/detection/test_language.py::test_banned_words_rejected`; `tests/agents/test_grounding.py::test_language_violation_regenerates_once_then_placeholder` | Implemented |
| Every dossier claim cited and code-checked; the critic cannot promote an unchecked claim; no claim can be "supported" unchecked | `agents/grounding.py`, `agents/pipeline.py` | `tests/agents/test_grounding.py::test_check_claims_never_returns_supported`; `tests/agents/test_grounding.py::test_critic_cannot_promote_unchecked_claim`; `tests/agents/test_grounding.py::test_amount_not_in_cited_records_is_unsupported` | Implemented |
| Run and daily token budgets | `agents/gateway.py` | `tests/agents/test_gateway.py::test_run_budget_checked_before_call`; `tests/agents/test_gateway.py::test_daily_cap_resets_at_utc_midnight` | Implemented |
| Secrets, tokens and headers never in the audit log | `api/audit.py` | `tests/api/test_audit.py::test_credential_keys_refused`; `tests/api/test_auth.py::test_401_audit_never_contains_token` | Implemented |
| Browser security: `Cache-Control: no-store`, `nosniff`, CORS only for one explicit origin | `api/main.py` | `tests/api/test_cases_api.py::test_security_headers`; `tests/api/test_cases_api.py::test_cors_only_for_web_origin`; `tests/api/test_cases_api.py::test_wildcard_web_origin_refused` | Implemented. The web app sets no CSP header of its own (R-12 in the threat model). |

### 5.4 Hosted pilot environment (spec 5.5)

Everything in this table is **built, not deployed**. The evidence is offline: compiled-template tests (`tests/infra`, run with `RUN_INFRA_TESTS=1`) and workflow tests (`tests/infra/test_deploy_workflow.py`). Nothing has run against Azure.

| Item | Status |
|---|---|
| Hub VNet: Azure Firewall egress allow-list, Application Gateway WAF_v2, private DNS, Monitor Private Link Scope | Built, not deployed (`hub.bicep`, `firewall.bicep`, `appgw.bicep`, `monitor.bicep`) |
| Spoke VNet: internal Container Apps environment, private endpoints for PostgreSQL, Key Vault and storage, NSGs | Built, not deployed (`network.bicep`, `apps.bicep`, `keyvault.bicep`, `storage.bicep`, `postgres.bicep`). The registry is GitHub Container Registry, outside the boundary, so there is no registry private endpoint. |
| One non-root image per service, managed identity per service, migration job under a separate role | Built, not deployed (`infra/modules/identities.bicep`, the `bootstrap` job in `apps.bicep`; images built in `ci.yml`) |
| GitHub Actions OIDC deploy with `what-if` and manual approval | Built, not run (`.github/workflows/deploy.yml`; separate plan and deploy identities) |
| Key Vault signing of run tokens against a real vault | Built, not exercised live |
| Pilot load path (synthetic data for the smoke test) | Built, not deployed (`pilot-load` job); Plan C's pilot kit replaces its dataset |
| Contract agent, contract tool server, contract documents, contract injection suite | Planned (Plan C) |

### 5.5 Pilot infrastructure controls (built, not deployed)

| Ref | NIST 800-53 | Control | Implemented in | Evidence | Status |
|---|---|---|---|---|---|
| SC-7 | SC-7, SC-7(5), SC-7(21) | Boundary protection: one public ingress (Application Gateway WAF_v2, Prevention mode, ports 80 and 443 only, 80 redirects to 443); no public endpoint on the Container Apps environment, Key Vault, storage, PostgreSQL or the log workspace; NSGs deny Internet inbound; all spoke egress goes to the firewall by UDR, allowed only to the FQDN list in section 3a; no Bastion or jump box. | `infra/modules/appgw.bicep`, `hub.bicep`, `network.bicep`, `firewall.bicep`, `keyvault.bicep`, `storage.bicep`, `postgres.bicep`, `monitor.bicep` | `tests/infra/test_main_arm.py::test_public_network_access_is_disabled`; `::test_every_nsg_has_an_explicit_inbound_deny_from_internet`; `::test_firewall_is_basic_with_an_exact_fqdn_allow_list`; `::test_spoke_route_next_hop_is_the_firewall_private_ip`; `::test_appgw_is_waf_v2_in_prevention_with_drs_21_and_bot_manager` | Built, not deployed. Basic has no DNS proxy or network FQDN rules and no TLS inspection, so an allowed host is allowed for any content (TM-14). |
| SC-8 | SC-8, SC-8(1), SC-13 | Transmission confidentiality: TLS terminated at the gateway with the operator's certificate; HTTPS from the gateway to the web app; peer-to-peer encryption inside the Container Apps environment; tool servers and API reached over the internal environment only; PostgreSQL and storage over TLS on private endpoints. | `infra/modules/appgw.bicep`, `apps.bicep`, `postgres.bicep`, `storage.bicep` | `tests/infra/test_main_arm.py::test_appgw_listeners_redirect_http_and_terminate_tls_with_the_key_vault_cert`; `::test_appgw_backend_is_https_to_the_web_fqdn_with_a_healthz_probe`; `::test_environment_is_internal_with_peer_encryption_and_consumption_only` | Built, not deployed. Certificate expiry is not alerted (TM-15). |
| AC-6 | AC-6, AC-6(9), AC-3 | Least privilege: one user-assigned managed identity per service; every Key Vault role is scoped to one key or one secret, none at vault scope; tool servers get a custom role with only `keys/read` (no sign, no private key); the API and worker log in to PostgreSQL as members of `app_runtime` (no DDL), each tool server as its own `mcp_reader` member with read-only sessions, migrations only through the `bootstrap` job; the deploy workflow's plan identity is read-only and the deploy identity holds Contributor plus a role-assignment right constrained by an ABAC condition to three fixed roles and service principals, and cannot write role definitions (the custom reader role is created by the user from `infra/roles/run-token-public-key-reader.json`). | `infra/modules/identities.bicep`, `secrets.bicep`, `postgres.bicep`, `apps.bicep`; `docs/runbooks/pilot-deploy.md` (step 2) | `tests/infra/test_main_arm.py::test_key_vault_role_assignments_are_exact_principal_role_scope_triples`; `::test_public_key_reader_role_is_one_data_action`; `::test_every_app_and_job_has_its_own_identity`; `::test_bootstrap_principals_map_six_logins_to_their_groups` | Built, not deployed. |
| IA-2 | IA-2, IA-2(1), IA-5, IA-9 | Identification and authentication: users sign in through Entra ID with MFA (S1); services authenticate to Key Vault, PostgreSQL (Entra-only, no password) and Foundry by managed identity; GitHub reaches Azure by OIDC federation with no stored cloud credential, one federated credential per environment. | `infra/modules/postgres.bicep`, `apps.bicep`, `.github/workflows/deploy.yml`, `api/auth.py` | `tests/infra/test_main_arm.py::test_postgres_has_two_entra_admins_and_stays_entra_only`; `::test_worker_environment_uses_http_tools_key_vault_signing_and_foundry_entra`; `tests/infra/test_deploy_workflow.py::test_permissions_are_oidc_and_read_only` | Built, not exercised live (Entra sign-in and the Foundry role are the user's steps). |
| AU-6 | AU-6, AU-2, AU-12 | Audit review: diagnostics from the gateway, firewall, Key Vault, storage, PostgreSQL and Container Apps go to the private workspace; alert rules fire on failed or stale audit-chain verification and a budget alert on spend, all to the operator mailbox. Query access is Disabled (private only), so routine log review is a change-controlled step, not an everyday one (TM-13). | `infra/modules/monitor.bicep`, `alerts.bicep` and each module's diagnostic setting | `tests/infra/test_main_arm.py::test_alerts_cover_audit_verification_and_budget`; `::test_firewall_logs_to_the_workspace_with_resource_specific_tables`; `::test_workspace_is_private_and_query_access_is_a_parameter` | Built, not deployed. |
| CM-7 | CM-7, CM-6, CM-2, SI-7 | Least functionality and configuration control: `prod_app()` and the worker refuse `APP_ENV=dev`, `DEV_*` variables, in-process tools and a local signing key; images are deployed by `sha256` digest only, after `gh attestation verify` against `ci.yml` for the commit; the firewall allows only the fixed FQDN list; deploys run `what-if` first and apply only after manual approval in a protected environment limited to `main`. | `api/main.py`, `agents/worker.py`, `.github/workflows/deploy.yml`, `infra/modules/apps.bicep`, `infra/modules/firewall.bicep` | `tests/infra/test_main_arm.py::test_no_dev_variable_and_no_local_signing_key_anywhere`; `::test_images_are_deployed_by_digest_from_the_images_parameter`; `tests/infra/test_deploy_workflow.py::test_attestation_is_bound_to_this_repos_ci_build_of_this_commit`; `::test_deploy_is_gated_by_the_pilot_environment_and_plan_is_not` | Built, not run. The GitHub environment settings (reviewers, `main`-only) are the user's step; the tests cover the workflow file, not the repository settings. |

## 6. Before real data or Azure Government

These are tracked, not built in Plan A (spec 5.4). None is in place:

- A signed ATO and StateRAMP boundary, and interconnection or data-sharing agreements with source agencies.
- Claude inside the Azure Government boundary (Foundry), or an approved alternative. Today it is not offered there.
- A locked WORM retention policy on audit storage once the records officer sets the period (the immutability policy in `storage.bicep` is deliberately unlocked), and an external anchor for the audit head.
- A customer-managed key for `agent_steps`, or minimising or purging it.
- A privacy impact assessment and a records-retention schedule.
- Malware scanning for real uploads, and a tolerance review of the PDF intake rules against real documents.
- Confidential handling of bid records until award (need-to-know per case).
- A filled-in security contact in `SECURITY.md` (it still holds a placeholder).

## 7. Maintenance of this document

Update the SSP-lite table whenever a control, its test or its status changes. A row may be marked Implemented only when
its cited test exists and passes. A row whose control has never run in its real environment (a CI job on GitHub, Entra, Key Vault)
is marked "Implemented, not yet exercised live". The residual risks that go with these controls are in `docs/threat-model.md`.
