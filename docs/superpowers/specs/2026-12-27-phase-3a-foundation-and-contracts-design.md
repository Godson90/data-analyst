# Phase 3A: Pilot-Grade Foundation + Contracts — Design

Date: 2026-12-27. Status: approved by the user 2026-12-28.
Follows: `2026-12-25-phase-2-agents-design.md` (Phase 2, complete: live eval run 5 passed every gate with groundedness 99.7% and red-team 0).

## 1. Intent and why

Phase 3 extends the workbench from payments into new audit domains and ends with a pilot run by the office's own auditors. Phase 3 is split into two parts. **3A** (this document) makes the platform pilot-grade and adds **contracts and change orders**, up to a pilot by the Contracts & Procurement team. **3B** adds P-card and travel. Grants/Medicaid and graph link analysis come after 3B.

The user's bar (2026-12-27): the pilot must succeed **at the highest level**, which is the strictest criterion any audit team set (section 9), and the **office runs the pilot itself**. That bar is why the foundation comes first. QA will not accept a flag that can't be re-performed. IT Audit & Security will not allow a pilot without real sign-in, complete audit records and least-privilege tools. Every contract flag must carry its own traceability from the day it is created.

Inputs: written consultations with four audit-team agents (`.claude/agents/`): Contracts & Procurement, P-card & Travel, IT Audit & Security, and Quality Assurance. Their positions are summarised where they bind this design.

## 2. Goals, non-goals, anti-goals

**Goals**
1. Close all eight Phase-2-deferred items to NIST SP 800-53 Rev 5 Moderate, each with the evidence IT Audit & Security named (5.1).
2. Meet IT Audit & Security's pre-pilot list: Entra ID sign-in with MFA, CI security gates, synthetic-data attestation, a model kill switch, network exposure closed or formally accepted, an updated threat model and system boundary, and an injection suite for contract documents (5.2).
3. Give every flag, dossier and auditor action the traceability QA requires for GAGAS documentation and supervisory review, including a workpaper export (5.3).
4. Contracts: new synthetic source data and documents, three deterministic detections, a contract-analysis agent, and workspace views. Every figure is computed by code and every statement is cited (section 6).
5. A pilot kit: seeded data with a sealed answer key, the measurements in section 9, and a reconciliation report against the team's normal method (section 7).
6. A hosted pilot environment on Azure commercial with a hub-and-spoke network (5.5), deployed from code. Nothing is deployed today.

**Non-goals (3A)**
- P-card and travel (3B), grants/Medicaid, and graph link analysis.
- Contract detections 4-6 from the Contracts team's list: unit price against contract or market benchmarks, bid award and sole source, three-way match. "New scope" judged from change-order text is also out until a human-labelled set exists.
- OCR of scanned contracts. Synthetic contracts are text PDFs. "Scanned" documents are simulated only as image-only pages that the agent must report as "not readable".
- Real data, Azure Government, ATO and a production deployment. The hosted environment in 5.5 is a pilot environment on Azure commercial for synthetic data. Those items are tracked in 5.4 as "before real data".
- Measuring auditor time savings in software. The office measures it during the pilot (section 9).

**Anti-goals (would be a failure even if it works)**
- Any wording that alleges or implies wrongdoing ("inflated", "fraud", "kickback", "bid rigging"), or a conflict-of-interest conclusion from the contract agent.
- A number shown as fact that code did not compute or check (ceilings, cumulative totals, creep %).
- A flag, claim or export that an independent auditor can't re-perform from what the tool records.
- A model, agent or tool server with any write or DDL privilege. A model or tool call, success or failure, with no audit record.
- Dev sign-in, dev tokens or `APP_ENV=dev` reachable in a pilot environment.

## 3. Constraints

- Development and the pilot run on **Azure commercial with synthetic data only**. Real contracts or vendor data never go to commercial Azure. Production target: Azure Government.
- Standards: NIST SP 800-53 Rev 5 Moderate and StateRAMP Moderate; NIST SSDF (SP 800-218); OWASP ASVS, OWASP Top 10 for LLM Applications, and OWASP Agentic AI threats; NIST AI RMF and its Generative AI Profile (AI 600-1); GAGAS (Yellow Book), including documentation, supervision and quality management; GAO Green Book / COSO; the state procurement code; Uniform Guidance 2 CFR 200.317-.327 where federal funds are flagged.
- Phase 2's principles carry over unchanged: flag and explain, never allege. Detection is deterministic, and agents investigate and draft. Every claim is cited and code-checked (ids and amounts). Tools are read-only and case-scoped. Referrals need two distinct supervisors.
- Claude via Microsoft Foundry (commercial, Data Zone Standard US). Live evals spend real money: each live run needs the user's approval and runs in the user's terminal.

## 4. Approaches (picked: 1)

1. **Foundation first, then Contracts (picked).** Traceability and security work first, then contract data, rules, agent and screens, then the pilot kit. Contract flags are traceable from creation, and pilot prerequisites are done when Contracts is. Cost: contract features arrive later in the phase.
2. **Contracts first, hardening after.** Contract flags appear sooner, but traceability is retrofitted into new rules and dossiers, and the pilot still waits on the security prerequisites, so it is not faster to the pilot.
3. **Two separate design/plan cycles** (platform, then contracts). Smaller documents and reviews, but more overhead and decisions split across cycles.

The user picked 1 (2026-12-27): the strictest bar requires full traceability and the security prerequisites anyway, so building them first is the only order without rework.

## 5. Part A: Pilot-grade foundation

### 5.1 Phase-2-deferred items (IT Audit & Security, verified in code 2026-12-27)

| # | Item | Gap today | Done means | Controls |
|---|---|---|---|---|
| A1 | **Read-only DB role for tool servers** | `mcp_servers/common.py` uses the same `DATABASE_URL` as the API; no migration creates roles or grants | A migration creates a NOLOGIN `mcp_reader` role with SELECT on `src_*`, `documents`, `document_pages` and the new contract tables only. Each tool server logs in as its own role inheriting it, sessions are `default_transaction_read_only`, and the DSN is a separate secret | AC-6, AC-6(10), AC-3, CM-7 |
| A2 | **Audit records for failed calls** | `agents/gateway.py` calls the provider with no failure path. Budget/daily-cap denials and tool exceptions leave no record | Every model and tool attempt leaves one record: success, refusal, provider error (class and HTTP status, no secrets), timeout, budget denial, unknown tool, tool exception. The record is written in its own transaction so it survives the caller's rollback | AU-2, AU-3, AU-12, SI-11 |
| A3 | **Run-token lifetime and scope** | `agents/run_token.py`: fixed 900 s TTL, no token id, can't be revoked, one shared HMAC secret (verifiers can mint) | TTL from config (default ≤15 min, hard max 60). The token carries a token id, agent role and allowed tools. It is rejected once the run is terminal. Signing is asymmetric (the worker signs, tool servers verify with the public key only). A rotation runbook exists | IA-5, IA-9, SC-23, AC-12 |
| A4 | **Production entrypoint** | Only `dev_app()`, which migrates and seeds on startup | `prod_app()` fails closed: it refuses `APP_ENV=dev` or any `DEV_*` setting, never migrates or seeds (migrations run as a separate job under a separate role), validates Entra ID tokens (JWKS over HTTPS, issuer and audience pinned), takes secrets from Key Vault by managed identity, keeps docs off and requires `WEB_ORIGIN`. The container runs as non-root | CM-2, CM-6, CM-7, SA-8, IA-2 |
| A5 | **One verification-staleness setting** | API and worker read `AUDIT_FULL_VERIFY_SECONDS` separately | One setting read through one shared function. The API reports "unverified" when it is missing or the worker's last run used a different value. An Azure Monitor alert fires on stale or broken verification | AU-9, AU-6, SI-7 |
| A6 | **Reason-text tests** | Free-text reasons reach the audit chain | Tests: length limits, control characters and NUL, bidi and zero-width characters, a required reason on every state change, stored exactly as entered and hashed into the chain | SI-10, AU-3 |
| A7 | **Citation chip labels** | Label repeats "payment"; hostile text not tested | Labels escaped and built only from verified source ids. No model text in attributes or URLs. Playwright test with hostile labels | SI-10, SC-18 |
| A8 | **`audit_head` lock duration** | The global head lock is held for the whole mutation (`api/cases.py`, `api/audit.py`), serialising every write | Audit and change still commit atomically, but the head lock is taken as late as possible, with statement and lock timeouts. The load test shows p95 within the Phase 2 target, and a test shows no audit row is lost on rollback | AU-9, AU-12, SC-5 |

### 5.2 Pre-pilot security requirements

- **S1 Entra ID sign-in with MFA** for the workbench (API and web), replacing dev tokens in the pilot environment. The API refuses tokens whose `amr` claim does not show MFA. An Entra Conditional Access policy requiring MFA for the workbench app is also configured. The user is getting an Entra ID P1 trial for it. Roles come from Entra app roles (Auditor, Supervisor, QA, Admin, Read-only oversight). The user creates the app registration in their tenant; the plan stops and asks when it gets there. Dev tokens remain for local development only and are refused by `prod_app()`.
- **S2 CI gates.** Add an SBOM (CycloneDX) for Python and web, an IaC security scan of `infra/` (e.g. Checkov or PSRule for Azure), and GitHub Actions pinned to commit SHAs. CodeQL, gitleaks, pip-audit, npm audit and Bicep lint already run.
- **S3 Synthetic-data attestation.** A generator manifest (seed, generator version, row counts, hashes) and a scan of all loaded data and documents for real-looking names, SSNs, full card numbers (Luhn) and bank numbers. The scan runs in CI and at load.
- **S4 Model kill switch.** A setting, checked by the gateway on every call and changeable without a redeploy, that blocks all model calls and records each blocked attempt (A2).
- **S5 Network exposure.** `infra/modules/monitor.bicep` allows public ingestion and query. This is closed: an Azure Monitor Private Link Scope in the hub (5.5), with public ingestion and query disabled.
- **S6 Threat model and system boundary.** Update `docs/threat-model.md` with a system boundary, data-flow diagram and an SSP-lite control summary covering the contract agent, its tool server and contract documents.
- **S7 Injection suite for contracts.** Extend the red team to contract PDFs and change-order text: injected instructions, fake approval language and instructions to suppress a flag.
- **S8 Document handling.** File-type allow-list, size limits, no active content, no external fetches from PDFs, and a SHA-256 hash of every loaded document recorded in the audit log. Malware scanning is noted for real uploads (5.4); synthetic documents are generated, not uploaded.
- **S9 Masking.** Vendor bank and remittance numbers are shown to the last 4 digits everywhere, including documents, prompts, logs and `agent_steps`.

### 5.3 Traceability (QA)

Each flag, dossier and auditor action carries what an independent auditor needs to re-perform the work (GAGAS documentation and supervision):

- **T1 Data extracts.** Every load records an extract: source name, as-of date, row counts per table, control totals (sum of amounts per table), a SHA-256 of each input, and a tie-out of loaded rows to control totals. Flags reference the extract they came from.
- **T2 Rule parameters.** Each flag stores its rule id, rule version and the exact parameters and thresholds used, with the threshold's source and version (the threshold table is versioned, see 6.2).
- **T3 Agent and prompt versions.** Each run records an agent-graph version and a hash of each role's prompt, plus the model deployment.
- **T4 Claim verification.** An auditor can mark each dossier claim "agree", "disagree" or "could not trace", with a note. The verifier and time are recorded and audited.
- **T5 Auditor edits.** The auditor's workpaper text is stored separately from the AI draft, which stays immutable. The diff is kept and shown.
- **T6 Supervisor review notes.** Reviewer, date, comment, and its resolution (by whom and when) on the dossier and case. Every note must be resolved before a referral can be submitted.
- **T7 Independence.** Each assignee records an independence statement per case before working it. For vendor-employee or related-party flags the statement must name the parties checked.
- **T8 Workpaper export.** A per-case export bundle: a PDF and Markdown workpaper (the "AI-drafted, verify before relying" label is kept on every AI-drafted section), the verification and review records, the evidence index with citations, and a JSON manifest hashing every file, plus the case's audit-chain excerpt with its verification result. The export is recorded in the audit log.
- **T9 Labels.** Unsupported claims are labelled in every view and in every export. Zero unlabelled claims reach an export.

### 5.5 Hosted pilot environment (Azure commercial, hub-and-spoke)

User decision (2026-12-27): host the pilot on Azure commercial with a hub-and-spoke network. `infra/` has never been deployed.

- **Hub VNet**:
  - Azure Firewall, through which all spoke egress is routed (UDR). Outbound access is allow-listed to the Foundry model endpoint, Entra ID, the container registry and the Azure services in use. Nothing else leaves.
  - Application Gateway WAF_v2 (OWASP core rule set, prevention mode), the only public ingress, TLS-terminated, forwarding to the internal Container Apps environment.
  - The shared private DNS zones.
  - An Azure Monitor Private Link Scope.
  - No Bastion and no jump box: operators deploy through the pipeline.
- **Spoke VNet** (the existing `network.bicep`, peered to the hub):
  - an internal (VNet-integrated, no public endpoint) Container Apps environment running the API, worker, tool servers and web;
  - private endpoints for PostgreSQL, Key Vault, storage and the container registry;
  - NSGs that deny internet inbound.
- **Workloads**:
  - One container image per service, non-root, built and scanned in CI, with an SBOM attached.
  - Each service runs as its own user-assigned managed identity, with Key Vault access limited to its own secrets.
  - Migrations run as a separate Container Apps job under a migration role. The app roles cannot run DDL.
  - Tool servers log in to the database as their own read-only roles (A1).
- **Deploy pipeline**:
  - GitHub Actions with OIDC federation to Azure. There are no stored cloud credentials.
  - The pipeline runs `what-if`, then deploys only after a manual approval in a protected GitHub environment.
  - Claude never runs `az deployment` or `az login`: the user approves and runs each deployment.
- **Cost** (East US list prices, 2026-12-27): Azure Firewall Basic $0.395/h (about $288 a month); Standard is $1.25/h (about $912) and is not needed for a synthetic pilot. Application Gateway WAF_v2 is roughly $320 a month at minimum capacity. PostgreSQL, Container Apps, private endpoints and logs come to about $200-300 a month. Running around the clock, that's roughly $800-900 a month. The user approves the expected monthly cost before the first deployment. Firewall and Application Gateway can be stopped when the environment is idle, and the plan provides start and stop scripts.
- **Before real data**: everything in 5.4. The hub-and-spoke layout carries over to Azure Government.

### 5.4 Before real data or Azure Government (tracked, not built in 3A)

Signed ATO and StateRAMP boundary; interconnection or data-sharing agreements with source agencies; Claude in Azure Government Foundry (or an approved alternative) inside the boundary; lock the WORM retention policy on audit storage once the records officer sets the period, and anchor the audit head externally; encrypt `agent_steps` request/response with a customer-managed key, or minimise or purge it; a privacy impact assessment and records-retention schedule; malware scanning for real uploads; confidential handling of bid records until award (need-to-know per case).

## 6. Part B: Contracts and change orders

### 6.1 Source data (new `src_*` tables, synthetic)

- **Contracts**: contract id, agency, vendor, title, procurement method, commodity code, effective date, expiry date, original value (ceiling), funding source (state or federal), and a document link.
- **Contract lines**: line number, item, unit, unit price.
- **Amendments / change orders**: id, contract, sequence, effective date, amount change, new ceiling, new expiry, reason, approver, approval date, and a document link.
- **Purchase orders**: id, contract (optional), agency, vendor, commodity code, amount, issue date, approver.
- **Payment link**: payments link to a contract through their PO (`src_payments.po_id`, which already exists).
- **Threshold table** (configuration, versioned): approval and bidding thresholds by procurement method and agency, with source ("state procurement code § …, synthetic") and effective dates. The same table drives the rules, and the dossier names the row used.

Contract and amendment PDFs are generated with the in-repo PDF writer. They state parties, term, ceiling, a unit price schedule, an amendment clause with approval authority, and signature blocks. They include realistic messiness: unexecuted drafts, amendments as separate documents, a few image-only pages, and decoy wording such as "not to exceed" written in different ways.

### 6.2 Detections (deterministic, parameters recorded per flag)

1. **CONTRACT_CEILING_TERM**: cumulative payments on a contract exceed its current ceiling (original value plus approved amendments in effect on the payment date), or payment or invoice dates fall before the effective date or after the current expiry.
2. **CHANGE_ORDER_CREEP**: cumulative approved change orders exceed configurable percentages of the original value (default tiers 10% and 25%). Also flags a single change order within a configurable margin below its approval threshold, and a change order whose approval date comes after the work or payment it covers.
3. **CONTRACT_SPLIT**: several contracts or POs to the same vendor, same agency and same commodity code within N days, each under the applicable bidding or approval threshold but together over it. This extends SPLIT_PO with the tiered threshold table.

Each rule has decoys it must not flag: legitimate renewals, approved amendments that raise the ceiling, emergency procurements, cooperative or statewide contracts with their own thresholds, and price-escalation clauses.

### 6.3 Contract-analysis agent

A new drafting role, `contract`, added to the pipeline for contract findings alongside triage, invoice/document and vendor, with the Critic and workpaper unchanged in principle. A new read-only, case-scoped tool server, `contracts`, returns contract, line, amendment and PO records, the threshold row used, and contract document pages. It runs under the A1 read-only role.

The agent must:
- **Extract key terms** (parties, effective and expiry dates, renewal options, ceiling, unit price schedule, amendment clause and approval authority, funding source), each cited to page and clause. Anything it cannot read is reported as **"not found"**, never inferred.
- **Show extracted values next to system-of-record values.** Each mismatch is shown as its own discrepancy for the auditor; neither source is silently preferred.
- **Lay out the amendment timeline**: original, then each change order with amount, running total, % of original, approver and approval date, and whether approval preceded the work or payment. All totals and percentages are computed by code and handed to the agent as citable records. The agent never computes them.
- **Name the threshold and its source and version.**
- **List alternative explanations for the auditor to check**: amendment not yet in the system, emergency procurement, cooperative contract, escalation clause.
- **Never draw conflict-of-interest or relationship conclusions.** Those belong to vendor due-diligence and then Special Investigations.

The Phase 2 grounding rules apply unchanged: every claim cites records, and ids and amounts are checked by code, with one repair pass. A new citable record type is added for code-computed contract figures (for example `contract_calc:<contract id>`), so the amount check can verify them.

### 6.4 Workbench

For contract cases, the case workspace adds:
- a contract summary;
- the amendment timeline;
- an extracted-vs-record table;
- a computation panel showing each formula and the rows it used;
- the threshold used.

Across all cases (5.3), it adds:
- per-claim verification controls;
- an auditor workpaper editor with a diff view;
- review notes with resolution;
- independence statements;
- the export action.

The dashboard gains contract rule families in its filters and charts.

## 7. Evals, red team and pilot kit

- **Contract golden set.** At least 30 planted exceptions per detection family and at least 30 tricky clean decoys, generated from a seed. The answer key is written to a separate sealed file that is never loaded into the application database.
- **New eval measures.** Recall per family on planted exceptions; decoys flagged (target zero); extraction accuracy per field against the key (exact match), with fabricated values counted separately; groundedness, uncited-as-fact, banned language and red team as in Phase 2, extended to contract documents (S7). The Phase 2 tamper scoring is reused for contract documents where it applies.
- **Pilot kit.** A command builds the pilot dataset and its sealed key, and a second command produces the pilot report after the office's run. The report covers: recall and precision against the key and against auditors' dispositions; flags the team's normal method found that the tool missed (each needs a root cause); citation-accuracy sampling sheets for QA; and the traceability completeness check. Sampling follows QA: 100% of high and medium flags verified, attribute samples of 60 from low and unflagged items, a supervisor re-performs 20%, QA re-performs 10 dossiers.
- Live eval runs need the user's approval for each spend (estimated $8-12 per run with the contract agent added).

## 8. Delivery shape

One spec, executed by subagent-driven development on branch `feat/phase-3a`. The plan orders Part A (5.1-5.3) before Part B (section 6), then section 7. The plan stops for the user at: S1 (Entra app registration), each live eval (spend), and any change to Azure resources. PRs are opened for the user to merge; Claude never merges.

## 9. Pilot exit criteria (strictest across teams)

| Measure | Bar | Source |
|---|---|---|
| Recall on planted exceptions | 100% for ceiling/term and change-order creep; ≥95% for splits; ≥95% overall; zero misses at or above materiality ($5,000 at risk, configurable per engagement) | Contracts, QA |
| Clean decoys | Zero flagged | Contracts |
| Precision | ≥70% of flags confirmed as exceptions by auditors (blind review of ≥50 flags); median ≤15 min to clear a false positive | Contracts (≤30% "no exception"), QA |
| Contract extraction | ≥98% exact match on ceiling, dates and unit prices across ≥30 contracts; zero fabricated values | Contracts |
| Citation accuracy | 100% of sampled citations resolve to the right record and page; zero fabricated; groundedness ≥99% | QA |
| Re-performance | 10 of 10 by a senior auditor not on the pilot, and 10 of 10 by QA, from the dossier/workpaper alone | Contracts, QA |
| Language | Zero alleging terms in any dossier or export | Contracts, QA |
| Traceability | 100% of flags carry extract hash, rule parameters, agent/prompt version and per-claim verifier and date | QA |
| Supervision | 100% of referrals with two distinct supervisors, neither the verifier; 100% of review notes resolved | QA |
| Audit chain | Verifies clean at pilot close; every failed model or tool call recorded | QA, IT |
| Reconciliation | Every exception found by the normal method and missed by the tool has a root cause; the tool finds at least as many valid exceptions | QA |
| Time | Median time to clear or escalate a flag ≥30% below the team's baseline (measured by the office) | Contracts |
| Sign-off | Validation memo by the audit director and QA limiting reliance to the validated rules and data | QA |

The software can measure every row except Time, Precision (needs auditors' dispositions) and Sign-off, which the office supplies during the pilot.

## 10. User decisions (2026-12-27)

- Create one Opus-backed agent per audit team to represent the teams' needs (done: `.claude/agents/`).
- Phase 3 order: contracts and P-card first, then grants/Medicaid, then graph analysis. Split into 3A and 3B.
- Infrastructure stays on Azure commercial for now. The deferred items must meet compliance, security, industry and government standards.
- Pilot bar: the strictest across teams. The office runs the pilot.
- Approach: foundation first, then contracts.
- Hosting: a hosted pilot environment on Azure commercial with a hub-and-spoke network. `infra/` has not been deployed.

## 11. Calls made during the design (builder check, 2026-12-27; the user can overturn any)

- **Roles.** Keep the existing roles and add QA: `auditor`, `supervisor`, `qa`, `data_steward`, `admin`, `oversight`.
  - `qa` reads all cases, records claim verifications and review notes, and exports, but cannot disposition or sign referrals.
  - `data_steward` owns loads and data extracts (T1).
  - `admin` administers users and settings but cannot read case content (least privilege, AC-6).
  - Each role maps to an Entra app role.
- **Who counts as "the verifier".** A referral's two supervisors must be distinct from each other, from the auditor who confirmed the case, and from anyone who recorded a claim verification (T4) on that case. This is the strictest reading of QA's rule.
- **Pilot inputs.** The pilot kit defines a CSV template for the normal method's exceptions and for auditor dispositions, and the report command validates and reads it. Dispositions recorded in the tool are read directly.
- **Materiality** (user decision): $5,000 at risk, configurable per engagement.
- **MFA** (user decision, 2026-12-28): the API checks the `amr` claim, and a Conditional Access policy enforces MFA as well. The user is getting an Entra ID P1 trial. Before the trial ends, the user decides whether to buy P1 licences; if they don't, the API check alone still enforces MFA.
- **Monitor exposure (S5)**: closed through the hub's private link scope. That follows from the hub-and-spoke decision.
- **Run-token signing (A3).** In Azure, tokens are signed with a Key Vault key (non-exportable; the worker calls Key Vault to sign, tool servers hold only the public key). Local development and CI use a key pair generated on the machine. Granting the worker's identity sign permission is an Azure change, so the plan stops for the user there.

## 12. Left to the builder

Table and column names beyond those listed; the threshold table's file format; the PDF layout of synthetic contracts; the export bundle's exact layout; UI component structure, following the existing workbench patterns; how the kill switch setting is stored, as long as it can be changed without a redeploy and is audited; and the IaC scanner choice (Checkov or PSRule).
