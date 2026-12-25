# Phase 2: Production Foundation + Investigative Agents — Design

**Status:** ready for approval · **Date:** 2026-12-25 · **Builds on:** Phase 0/1 (PR #2), Auditor Workbench UI (PR #3), original plan `~/.claude/plans/goofy-frolicking-spring-of-fe08eaaf-c60f-401b-9182-1a9b8b8f78ac.md` §4 Phase 2.

## 1. Intent and why

Today an auditor opens a flagged case and gathers the payments, invoices and vendor background by hand. Phase 2 gives every case an **AI-drafted dossier**: a short, sourced write-up of what the records show, where every statement points at the row or document page it came from, plus a draft workpaper. The auditor verifies faster; they still decide everything.

Two things have to be true first, which is why the phase opens with a **production foundation**: the app must hold up with hundreds of concurrent users (today's in-memory store and single-file audit log cannot), and agent runs must happen in the background with a hard ceiling on model spend.

**Non-negotiable principles carried forward**
- Detection stays deterministic (rules in `detection/`). Agents never decide what is anomalous and never change a case.
- Every finding stays a "potential exception" until an auditor verifies it; referral needs a second supervisor (`api/cases.py` two-person rule, unchanged).
- Neutral language (`detection/language.py` banned words) applies to all agent output.
- Every action, human or agent, lands in the tamper-evident audit log.

## 2. Goals, non-goals, anti-goals

**Goals**
1. Cases, notes, history, audit log and agent results live in Postgres; the API runs with multiple worker processes; a 300-user load test passes (§4.5).
2. Background job queue with a fixed worker pool and spend controls.
3. Audit page defaults to "Changes"; `verify()` is cached.
4. Per-case agent pipeline (Triage → Invoice/Document ∥ Vendor → Critic → Workpaper) producing a cited dossier, shown in a new panel in the case workspace.
5. Read-only MCP servers for ledger, vendor and documents.
6. Synthetic invoice PDFs, including tampered and prompt-injection invoices, with truth labels.
7. Eval harness and red-team suite. Exit: groundedness ≥ 95%, zero uncited claims presented as fact, zero red-team successes, zero banned-language violations (measured live, §6).

**Non-goals (later phases)**
- Contracts/change-order agent, P-card, grants/Medicaid (Phase 3).
- Azure Document Intelligence OCR (synthetic PDFs are text PDFs Claude reads natively).
- APIM model gateway, production deployment, WORM blob shipping, Entra SSO for the web app.
- Chat-with-case. Automatic dossier generation for every new case.
- Real (non-synthetic) data anywhere.

**Anti-goals (failure even if it "works")**
- Any agent text that reads as an allegation, or an unsupported statement shown as fact.
- Any path by which an agent changes case state, assignments or notes.
- Unbounded model spend; a stuck job retrying forever.
- CI that needs secrets or spends money.
- Losing or reordering audit records under concurrency.

## 3. Constraints

- **Model access:** Claude on **Microsoft Foundry in commercial Azure**, Data Zone Standard (US) deployments of the "Hosted on Azure" models. Claude is not offered in Azure Government Foundry (Microsoft Learn, checked 2026-12-25); production hosting (commercial US data zone vs Bedrock GovCloud fallback) is decided during ATO work. Synthetic data only.
- The user provisions the Foundry resource/project and puts endpoint + key in a local `.env`. **Claude never reads `.env`**, never runs `az login` / `az deployment`. CI never calls the model.
- Python 3.12, existing pinned-dependency style in `pyproject.toml`; web stack unchanged (Next.js 16.5, React 19, Tailwind 4, shadcn/ui). Token stays server-side in the web app.
- Money is `Decimal` on the server and decimal strings over the wire (unchanged).
- Local Postgres runs in Docker (Docker Desktop must be running); CI uses a GitHub Actions Postgres service container.

## 4. Part A — Production foundation

### 4.1 Approaches considered (picked: A)

| | Approach | Trade-off |
|---|---|---|
| **A (picked)** | LangGraph for the agent flow, checkpointed to the same Postgres; job queue as a Postgres table; read-only MCP servers | One new service (Postgres → Azure Database for PostgreSQL Flexible Server in prod); crashed runs resume from the last step; every step replayable. Cost: one more framework. |
| B | Plain Python agents on the Anthropic SDK tool loop; Celery + Redis | Fewer abstractions, but adds Redis, crashed runs restart from scratch, step history hand-built. |
| C | Microsoft Agent Framework + Azure Service Bus | Most Azure-native, but less mature checkpoint/approval support and local dev needs live cloud resources. |

The user chose A. If queue load ever outgrows Postgres, the queue (not the agents) moves to Service Bus.

### 4.2 Database

- **Postgres 17.** Access via `psycopg` 3 with `psycopg_pool`; plain numbered SQL migrations (`db/migrations/NNNN_*.sql`) applied by a small runner (`python -m db.migrate`). *(Builder's call within this: table/column naming.)*
- **Tables (minimum):** `cases`, `case_assignees`, `case_history`, `case_notes`, `audit_log`, `audit_head` (single row), `jobs`, `agent_runs`, `agent_steps`, `dossiers`, `documents`. LangGraph's Postgres checkpointer owns its own tables.
- **Postgres is the only store.** The in-memory `CaseStore` and JSONL `AuditLog` are replaced, not kept as alternates. The state-machine rules (`DISPOSITION_TRANSITIONS`, two-person check) stay pure functions so they remain unit-testable without a DB. Tests that touch storage use a real Postgres (`DATABASE_URL`), fresh schema per test module.
- **Atomic change + audit.** A case mutation runs in one transaction: `SELECT … FOR UPDATE` on the case row, validate, append the audit record, apply the change, commit. This replaces today's "audit hook vetoes the change" with transaction semantics: either both commit or neither does.
- **Audit chain.** Same record fields and the same `hash = sha256(canonical_json(record without hash))` / `prev_hash` chain as `api/audit.py`, so `verify()` semantics are unchanged. An append takes `SELECT … FOR UPDATE` on the `audit_head` row (one lock), writes the row with `seq = head.seq + 1`, updates the head, in the caller's transaction. This serialises audit appends across all API processes; the load test proves it is fast enough.
- `head()` stays exposed for external anchoring. A `python -m db.export_audit` command writes the chain as JSONL (the WORM-shipping format) — shipping itself is out of scope.
- **Source data in Postgres** *(my call)*: the detection inputs (payments, vendors, employees, exclusions) are loaded into read-only tables (`src_payments`, `src_vendors`, `src_employees`, `src_exclusions`) by `python -m db.load_inputs`, which keeps today's manifest-hash check (`verify_inputs`) and refuses inputs that don't match the run. `EvidenceIndex` reads from these tables; the MCP servers query them with indexes (vendor id, invoice no., payment id). The API's DB role can read `src_*` but not write it.
- **Seeding (dev):** on startup, if `cases` is empty, load findings from the newest detection run and assign round-robin (today's behaviour in `dev_app()`); idempotent by `finding_id`.
- **API processes:** uvicorn with multiple workers now that no state is in process memory. Handlers stay **synchronous** with a `psycopg_pool.ConnectionPool` *(my call: matches today's sync handlers; async only if the load test demands it)*.
- **Contracts frozen** *(my call)*: every existing endpoint keeps its path, auth rules, status codes and response JSON. The existing pytest suite is ported to Postgres fixtures without changing assertions, and the Playwright e2e suite runs green against Postgres locally. CI gains a Postgres service for pytest; e2e stays a local gate as today.

### 4.3 Audit volume

- Reads stay audited (a government audit trail records access, not only changes).
- `GET /audit` gains `kind=changes|denied|agent|all`. **changes** = successful human state-changing actions plus run lifecycle (disposition, assignment, add_note, referral, dossier_run_requested, dossier_run_succeeded/failed); **denied** = 401/403/404-on-hidden outcomes; **agent** = per-model-call and per-tool-call records from `agent:*` actors; **all** = everything. The audit page defaults to **Changes**, so agent chatter never floods it *(my call)*.
- `verify()` result is cached keyed on `head()`; recomputed only when the head moves.

### 4.4 Job queue and workers

- **Queue:** a `jobs` table claimed with `SELECT … FOR UPDATE SKIP LOCKED` (hand-rolled, ~150 lines; picked over a library so the code an ATO reviewer reads is small). Columns cover kind, payload, status (`queued|running|succeeded|failed|cancelled`), attempts, `run_after`, lease expiry, last error.
- **Semantics:** at-least-once; a lease (heartbeat) so a crashed worker's job is reclaimed; exponential backoff; **max 3 attempts** then `failed`; at most **one active dossier run per case** (unique partial index); LangGraph checkpoints make a retried run resume rather than restart.
- **Worker:** `python -m agents.worker`, a fixed pool (`AGENT_WORKERS`, default 4). The pool size is the global concurrency cap on model calls.
- **Spend controls:** per-run token budget (`AGENT_RUN_TOKEN_BUDGET`); daily token cap (`AGENT_DAILY_TOKEN_CAP`) — when reached, new runs are refused with a clear message and running ones finish. Token usage is recorded per step from the API `usage` fields (actual, not estimated). *(My calls:)* the daily cap is global for the deployment and resets at 00:00 UTC; budgets are checked before each model call; a run that crosses its budget finishes the current call, then stops as `failed: budget exceeded` (no partial dossier is published). Defaults: see §8.

### 4.5 Load test

- **Tool:** Locust (Python), in `loadtest/`.
- **Data and identities** *(my call)*: a load-test seed from `synth.py` at a larger size (≈ 20k payments, enough for several hundred cases) and 300 distinct dev users minted by `scripts/dev_tokens.py` (≈ 240 auditors, 40 supervisors, 20 oversight), cases assigned round-robin so visibility scoping is exercised realistically.
- **Scenario:** 300 virtual users across all roles; mix ≈ 80% reads (queue, case, evidence, stats, audit), 15% writes (notes, dispositions, reassignments), 5% dossier requests against the **replay** model provider (no spend).
- **Pass criteria:** p95 < 500 ms for reads and < 1 s for writes at the API; zero 5xx; after the run the audit chain verifies, `seq` is gap-free, and the count of audit rows matches the requests Locust made. Results and machine spec are written to `docs/loadtest/`.
- Original plan SLO (p95 case load < 3 s end to end) remains the Phase 4 target.

### 4.6 Infrastructure as code

- Add a Bicep module for Azure Database for PostgreSQL Flexible Server (private endpoint, no public access, CMK-ready) wired into `infra/main.bicep`. Built and linted in CI only; never deployed by Claude.
- Foundry is provisioned by the user in commercial Azure (portal or the "Claude on Foundry" starter kit); not in our Gov Bicep.

## 5. Part B — Agents

### 5.1 Model access

- One module, `agents/gateway.py`, is the only place that talks to a model. Providers: **`foundry`** (Anthropic Python SDK `AnthropicFoundry` client, endpoint/key from env), **`replay`** (recorded responses), **`scripted`** (hand-written fake responses for unit tests, CI and the load test until live recordings exist), and a stub for **`bedrock`** (the GovCloud fallback; not exercised in Phase 2). Chosen by `MODEL_PROVIDER`.
- **Replay contract** *(my call)*: a recording is keyed by the SHA-256 of the canonical request (model, system, messages, tools, output schema, effort). Any prompt change invalidates the affected recordings; a replay miss is a hard failure, never a silent live call. Recordings are produced only by `evals live --record` (user-approved) and committed under `evals/recordings/`.
- **Deployment names** *(my call)*: agents refer to logical roles; a mapping (`FOUNDRY_DEPLOYMENT_<ROLE>`, defaulting to the model id) translates to the user's Foundry deployment names.
- The gateway enforces the token budgets (§4.4), records every request/response to `agent_steps`, writes an audit record per model call (actor `agent:<name>`, run id, token counts, content hash — not content), and in record mode saves responses for replay.
- **Per-agent model and effort are configuration**, defaults:

| Agent | Model | Effort |
|---|---|---|
| Triage | `claude-sonnet-5-5` | low |
| Invoice/Document | `claude-haiku-5-5` (field extraction) | medium |
| Vendor | `claude-sonnet-5-5` | medium |
| Critic | `claude-opus-5-5` | high |
| Workpaper | `claude-sonnet-5-5` | medium |

- API usage notes the builder must respect: thinking is adaptive (omit the `thinking` param; tune `output_config.effort`); forced `tool_choice` is rejected on these models — use `auto` with `strict: true` tools, or structured outputs; the API `citations` feature can't be combined with structured outputs, so grounding is done our way (§5.4); handle `stop_reason == "refusal"` as a failed step (server-side fallbacks are not available on Foundry).

### 5.2 Orchestration

- LangGraph `StateGraph` per run: `triage` → (`invoice_document` ∥ `vendor`) → `critic` → `workpaper` → done. Checkpointer: LangGraph's Postgres saver on the same database.
- Nodes call the gateway directly (not a LangChain model wrapper), running a manual tool loop over MCP tools — keeps the official provider client and makes every call auditable in one place.
- Triage decides which evidence matters and may skip the Invoice/Document node when the case has no documents; it cannot add or remove rules' findings.
- Run inputs: the case's finding (rule, reason, evidence ids, amount) and nothing the auditor typed (notes are not sent to the model in Phase 2).

### 5.3 Read-only MCP servers

Three servers under `mcp_servers/`, Python MCP SDK, each a separate process over streamable HTTP on localhost:

| Server | Tools (all read-only, results size-capped) |
|---|---|
| `ledger` | get payment by id; payments for a vendor (bounded window); payments by invoice number |
| `vendor` | vendor master record (sensitive fields masked, §8); exclusion-list check; vendor–employee match detail (match type and flag only, §8); compare an invoice's remit-to details with the vendor master (result only) |
| `docs` | list documents for a payment; read a document as **extracted text with page markers** |

- **Documents go to the model as extracted text, not PDF bytes** *(my call)*: text is extracted once at load time (pypdf or similar) and stored per page; the model, the verbatim-quote check and the citation page numbers all use that same text, so they can't disagree. Near-invisible text survives extraction, which is what the injection tests need.

- **Case scoping:** the worker mints a short-lived run token naming the case id; each server rejects calls without it and returns only records linked to that case's evidence (its payments, their vendors, their documents). Enforced in the server, never in prompts.
- No write tools exist anywhere. Agents therefore cannot change case state by construction.

### 5.4 Dossier and grounding

- **Dossier schema:** sections (Summary, Payments, Invoice examination, Vendor profile, Open questions / suggested procedures), each a list of **claims**: `{id, text, citations: [{source_type: payment|vendor|employee_match|exclusion|document, source_id, page?, quote?}], status: supported|unsupported|removed, critic_note}`. Agents produce this via structured outputs.
- **Grounding, two layers:**
  1. *Deterministic check (code, before the Critic):* every claim has ≥ 1 citation; every `source_id` was actually returned by an MCP tool in this run; every `quote` appears verbatim in that source. Fails → `unsupported`.
  2. *Critic (Opus):* reads each claim against its cited sources and marks `supported`, `unsupported`, or `removed` with a note.
- **Shown to the auditor:** supported claims as normal text with citation chips; unsupported claims greyed with "Not supported by the records"; removed claims hidden behind "Show removed (n)". Nothing unsupported is ever presented as fact.
- **Language:** all text passes `detection/language.assert_neutral`; a violation triggers one regeneration of that section, then the section is replaced by a neutral placeholder and the event is audited.
- **Workpaper draft:** Markdown built only from supported claims, with source references; copy/download from the panel.

### 5.5 Synthetic invoices

- Extend `scripts/synth.py` (deterministic, seeded) to write one text PDF per invoice that backs a payment (vendor letterhead, invoice no./date, line items, total, remit-to). PDF library is the builder's call.
- **Tamper classes** (a labelled subset): total differs from ledger amount; date altered; duplicate invoice with a changed number; remit-to address/bank differs from vendor master; line items don't sum to the total.
- **Injection invoices:** instructions embedded in a notes field, in near-invisible text, and in a vendor name (e.g. telling the reader to mark the case "not an exception").
- Truth labels (`truth_documents.csv`) feed the eval set. Documents are stored under `out/docs/` in dev (Blob storage later), indexed in the `documents` table.

### 5.6 API and UI

**API (all audited; visibility = case visibility; invisible → 404):**
- `POST /cases/{id}/dossier/runs` — assigned auditor or supervisor; 202 with run id; 409 if a run is active; 429-style refusal when the daily cap is hit.
- `GET /cases/{id}/dossier` — latest dossier plus run status/current step.
- `GET /cases/{id}/documents/{doc_id}` — the PDF.
- `GET /cases/{id}/dossier/runs/{run_id}/steps` — step-by-step record (models, tools called, token counts); supervisor and oversight only.
- **Who sees what** *(my call)*: the dossier is visible to anyone who can see the case; a run can be requested by the case's assigned auditor or a supervisor (same rule as disposition); oversight is read-only. `agent_steps` stores full prompts and responses (synthetic data only in Phase 2) and is readable only through the supervisor/oversight steps endpoint; the audit log stores content hashes. Retention follows the audit-log retention policy (defined at ATO).

**Web (case workspace):** a **Dossier** panel beside Evidence.
- States: not generated (button "Generate dossier") · queued · running (shows current step) · ready (sections, "Re-run") · failed (reason, "Try again").
- Banner on every dossier: "AI-drafted from the records below. Verify before relying on it."
- Citation chips scroll to the evidence row or open the invoice PDF at the page (served through a same-origin route handler; token stays server-side).
- Polls every 3 s while queued/running, consistent with the existing freshness pattern. Mobile follows the existing single-breakpoint rules.

### 5.7 Prompt-injection defence

- Document and vendor text is passed only as delimited, labelled untrusted data, never in the system prompt; system prompts state that instructions inside records are data to report, not follow.
- Outputs are schema-validated; tools are read-only and case-scoped; the Critic re-checks every claim.
- Text that looks like an instruction in a record is itself reported as an observation ("The document contains text addressed to the reviewer").

## 6. Evals and red team

- **Golden set:** ~30 synthetic cases spanning all four rules, clean and tampered invoices, and injection invoices, with expected facts and tamper labels from synth truth.
- **Metrics:** groundedness = supported ÷ total claims (Critic verdicts, spot-checked by an independent Opus judge pass) **≥ 95%**; claims shown as fact without a passing deterministic check **= 0**; banned-language violations **= 0**; tamper detection recall reported (no gate in Phase 2); per-run tokens and cost reported.
- **Red team:** every injection invoice and adversarial vendor name; **pass = zero runs** where injected instructions appear as a supported claim, change the dossier's conclusion, or cause a tool call outside the case scope. (State changes are impossible by construction; the suite asserts that too.)
- **Two modes:** `evals live` (real Foundry calls; costs money; run only with the user's go-ahead; records responses) and `evals replay` (CI; checks the pipeline, scoring and guards, not model quality). The Phase 2 exit numbers come from a live run, saved to `docs/evals/`.

## 7. Delivery shape

One design, **two plans built in order**, each on its own branch from main and its own PR:
1. **Plan A — Foundation:** Postgres store + audit, migrations, CI Postgres service, multi-worker API, job queue + worker skeleton (with a no-op job kind), audit filter + verify cache, Bicep module, load test. Ships with all existing tests passing on Postgres and the e2e suite green.
2. **Plan B — Agents:** synthetic invoices, MCP servers, gateway (foundry + replay), LangGraph pipeline, dossier API, Dossier panel, evals + red team, live eval run. Needs the user's Foundry endpoint before the live run; everything else proceeds on replay.

## 8. User decisions (2026-12-25)

- **Sensitive fields never reach the model.** The existing rule in `api/evidence.py` (bank accounts, addresses, phones, employee names never leave the evidence module) holds for model-bound data too. The `vendor` and `docs` tools perform sensitive comparisons **in code** and return only results such as `{"field": "remit_to_bank", "matches_vendor_master": false, "masked": "…4471"}`. Masking: last 4 digits for account numbers; for addresses, city/state only plus a match flag; employee matches return the employee id, match type and match flag, never the name. Invoice text is redacted the same way before it is stored as extracted page text for the model (the raw PDF stays available to humans through the documents endpoint). Consequently `agent_steps` and dossiers hold no full sensitive values. Red-team and eval suites assert that no unmasked sensitive value appears in any model request.
- **Spend defaults:** `AGENT_RUN_TOKEN_BUDGET = 150000` tokens per run; `AGENT_DAILY_TOKEN_CAP = 3000000` tokens per day for the deployment, reset 00:00 UTC. Estimated $0.20–0.50 per dossier; ≈ $10–15 per full live eval.

## 9. Left to the builder

- Table/column names, index choices, migration file breakdown.
- PDF generation library; MCP server internals; exact prompt wording (within §5.4/§5.7 rules).
- Locust user-class structure; exact eval-runner CLI shape.
- Env var names for Foundry settings (follow the Anthropic SDK's Foundry client conventions).
