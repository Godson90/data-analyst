# Plan: AI-Assisted Fraud & Improper-Payment Analytics for the State Auditor's Office

## Context
The State Auditor's Office reviews government spending mostly by statistical sampling, which misses rare, high-impact problems: duplicate payments, fake or altered invoices, inflated contracts and change orders, split purchases, and collusion between vendors and employees. The office needs an internal, multi-user AI application. It will test 100% of transactions from the State ERP, procurement, P-card/travel, and grants/Medicaid systems, rank the anomalies, and give trained auditors evidence they can explain.

**Non-negotiable principle:** the system *flags and explains*. It never alleges. Every finding stays a "potential exception" until a credentialed auditor verifies it. Referrals to enforcement (AG, Medicaid Fraud Control Unit, law enforcement) also need a second sign-off from a supervisor.

**Decisions made:** Azure Government as the host; Claude through Microsoft Foundry for the LLM (fallback: AWS Bedrock GovCloud over private link, behind a model gateway); all four data domains.

**Status note (Phase 3A, Plan A, 2026-12-29).** The design below is the target. What is built and tested today is narrower:
- Hosting: development and the pilot use Azure commercial with synthetic data only, because Claude is not offered in Azure Government Foundry. Production still targets Azure Government. **Nothing in `infra/` has been deployed, and Claude has deployed nothing.** Plan B built the hosted pilot; the user deploys it by hand from `docs/runbooks/pilot-deploy.md`.
- Boundary: the authorisation boundary, data-flow diagram with trust boundaries, data classification and the control table (each control with its file, its test and an honest status) are in `docs/system-boundary.md`. The threats met in this plan and the residual risks are in `docs/threat-model.md`.
- Not yet built: contract analysis, its tool server and its documents (Plan C). Built but never run live: Entra sign-in, Key Vault signing and the hosted network (Plan B; waiting on the user's tenant registrations and first deployment).

**Hosted pilot (Plan B: built, not deployed).** Bicep in `infra/` (entry `main.bicep`, placeholder parameters `main.parameters.pilot.json`, filled values in the `PILOT_PARAMETERS_JSON` environment variable, never committed):
- `hub.bicep`: hub VNet with the firewall, firewall-management, Application Gateway and link-scope subnets, their NSGs, and the eight shared private DNS zones. No Bastion, no jump box.
- `firewall.bicep`: Azure Firewall Basic; the only way out of the spoke is an application-rule allow-list (the Foundry host derived from `foundryResourceEndpoint`, Entra ID, image registries, Container Apps platform hosts).
- `appgw.bicep`: Application Gateway WAF_v2 (OWASP rules, Prevention mode), the only public ingress, TLS with the operator's certificate read from Key Vault by its own identity, forwarding to the web app only.
- `network.bicep`: spoke VNet peered to the hub, default route to the firewall, NSGs that deny Internet inbound, links to the hub DNS zones.
- `identities.bicep`, `secrets.bicep`, `keyvault.bicep`: one managed identity per service; the run-token key, the three application secrets and every role assignment scoped to one key or secret; a custom role that lets tool servers read only the public key.
- `postgres.bicep`: Entra-only PostgreSQL Flexible Server on a private endpoint; services log in with managed-identity tokens.
- `apps.bicep` (and `apps-dns.bicep`): internal Container Apps environment with the web, API, worker and three tool-server apps and the manual `bootstrap` (migrations) and `pilot-load` (synthetic data) jobs; images by digest.
- `monitor.bicep`, `alerts.bicep`, `storage.bicep`: private-only Log Analytics behind a Private Link Scope, alert rules and a budget, and the audit storage account.
- `.github/workflows/deploy.yml`: manual, OIDC federation, a read-only plan job (verifies image attestations, what-if) and a deploy job that waits for approval in the protected `pilot` environment. `scripts/azure/pilot-stop.sh` and `pilot-start.sh` stop and start the firewall and gateway to save cost.
- The pilot shows no original invoice files (document viewing is dev-only); agents read extracted text from PostgreSQL. Blob-backed document storage comes with Plan C.

---

## 1. Architecture

```mermaid
flowchart LR
  subgraph SRC[State Source Systems - read-only]
    ERP[ERP: AP/GL/Vendor/PO]
    PROC[Procurement & Contracts]
    PCARD[P-Card & Travel]
    GRANT[Grants & Medicaid Claims]
    EXT[External: SAM.gov exclusions, OIG LEIE, SOS business registry, Death Master File]
  end

  subgraph ING[Ingestion - Azure Data Factory, private endpoints]
    CDC[Batch/CDC extract] --> DQ[Data quality + PII tagging - Purview]
  end

  subgraph LAKE[Governed Lakehouse - ADLS Gen2 + Delta]
    BR[Bronze raw immutable] --> SV[Silver conformed] --> GD[Gold: features, vendor graph, entity resolution]
  end

  subgraph DET[Deterministic Analytics Engine - Databricks/Synapse Spark]
    RULES[Rules: dup payments, split POs, Benford, round-dollar, weekend/holiday, vendor-employee match]
    ML[ML: Isolation Forest, peer-group outliers, price benchmarking, graph link analysis]
    SCORE[Risk scoring + explainability SHAP]
  end

  subgraph AGT[Agent Layer - LangGraph on AKS]
    ORCH[Orchestrator / Case Planner]
    TRIAGE[Triage Agent]
    INV[Invoice & Document Agent - Doc Intelligence OCR]
    CON[Contract Analysis Agent]
    VEN[Vendor Due-Diligence Agent]
    NARR[Workpaper Drafting Agent]
    CRIT[Critic / Evidence Verifier]
  end

  subgraph GOV[AI Safety & Governance]
    GW[Model Gateway - APIM: authN, quotas, PII redaction, prompt-injection filter]
    LLM[Claude via Microsoft Foundry]
    EVAL[Eval harness + red-team suite]
    AUDIT[Immutable audit log: prompts, tool calls, outputs, approvals]
  end

  subgraph APP[Auditor Workbench - Next.js + FastAPI on AKS]
    UI[Case queue, evidence viewer, graph explorer, chat-with-case]
    HITL{Human verification gate}
    REF{Supervisor 2nd sign-off}
  end

  SRC --> ING --> LAKE --> DET --> SCORE --> ORCH
  ORCH --> TRIAGE & INV & CON & VEN --> CRIT --> NARR --> UI
  AGT <--> GW <--> LLM
  AGT -- read-only tools --> GD
  UI --> HITL -->|verified| REF -->|approved| CASE[(Case Mgmt / Referral package)]
  HITL -->|dismissed + reason| FEEDBACK[Label store - retrain]
  AGT & UI --> AUDIT
  ENTRA[Entra ID + PIM + Conditional Access] -.-> APP & AGT & LAKE
```

**How the layers split the work**
- **Detection is deterministic and reproducible.** Rules and ML in Spark produce the scored exceptions. The LLM does **not** decide what counts as anomalous, so every flag can be traced to a rule or model version. This is what makes the results defensible to auditing standards (GAGAS/Yellow Book) and in court.
- **Agents do the investigative legwork** on each exception: pull the related invoices and contracts, OCR scanned PDFs, compare unit prices with benchmarks, check vendors against exclusion lists and business registries, then draft a workpaper with a citation for every claim.
- **The Critic agent** rejects any statement that has no source row or document. Anything it rejects is shown as "unsupported" and never appears as fact.
- **Humans own every decision:** disposition (confirmed / not an exception / needs follow-up), allegations, and referrals.

---

## 2. Recommended agentic framework stack

| Concern | Choice | Why |
|---|---|---|
| Agent orchestration | **LangGraph (Python)** | Explicit state graphs with durable Postgres checkpointing, built-in `interrupt()` for human approval gates, and replayable runs for audit. It is model-agnostic, so the provider can be swapped through the gateway. |
| LLM | **Claude (Opus for case analysis, Sonnet for high-volume triage, Haiku for extraction)** through Microsoft Foundry | Strong long-document and contract reasoning, tool use, and no training on customer data. *Check that Claude is available in the Azure Government region; if not, use Bedrock GovCloud over private interconnect.* |
| Tools protocol | **MCP servers** (internal, read-only) | One governed interface per data domain: `ledger-mcp`, `contracts-mcp`, `vendor-mcp`, `docs-mcp`. RBAC and row-level security are enforced at the server, not in prompts. |
| Detection / ML | PySpark, scikit-learn, PyOD, **Splink** (entity resolution), NetworkX/GraphFrames, SHAP | Open and auditable, with a version-pinned model registry in MLflow. |
| Document AI | Azure AI Document Intelligence | Invoice and contract field extraction inside the Gov boundary. |
| Evals & observability | LangSmith (self-hosted) or Langfuse + OpenTelemetry → Azure Monitor/Sentinel | Traces every prompt and tool call; runs regression evals on golden case sets. |
| Runner-up | Microsoft Agent Framework (Semantic Kernel + AutoGen) | Pick this if the office standardizes on .NET or Copilot Studio. Its HITL and checkpoint support is less mature than LangGraph's today. |

---

## 3. Security & Agentic-AI SDLC (built in, not bolted on)

**Frameworks applied:** NIST AI RMF 1.0 with the GenAI Profile (AI 600-1), NIST SP 800-53 Rev 5 (Moderate/High), StateRAMP, OWASP Top 10 for LLM Apps (2025), OWASP Agentic AI Threats & Mitigations, NIST SSDF (SP 800-218), and the State's own IT security policy. Data-specific overlays: **HIPAA/42 CFR** (Medicaid claims), **IRS Pub 1075** (if tax data is joined in), and CJIS (only if referral packages go to law enforcement systems).

**SDLC gates (each must pass before moving on)**
1. **Plan:** AI use-case impact assessment, data classification, threat model (STRIDE plus OWASP Agentic threats such as tool misuse, memory poisoning, excessive agency, and prompt injection through invoice text).
2. **Build:** IaC (Bicep/Terraform) with policy-as-code, SAST (CodeQL), SCA/SBOM (Dependabot, Syft), secrets in Key Vault only, signed containers.
3. **Test:** unit and integration tests; **agent evals** for groundedness, citation accuracy, false-positive rate, and refusal to allege; a red-team suite with injected instructions in PDFs and vendor names; bias tests across vendor size, ownership, and region.
4. **Release:** model cards, a change advisory board, and a staged rollout to a pilot audit team.
5. **Operate:** drift monitoring, Sentinel alerts on unusual queries, quarterly red-teaming, and a re-validation on every model or prompt version change.

**Runtime controls**
- **Identity:** Entra ID SSO with MFA, Conditional Access, PIM for admins, and RBAC roles (Auditor, Senior/Supervisor, Data Steward, Admin, Read-only Oversight). Case-level ABAC limits auditors to their assigned engagements, and independence/conflict checks block auditors from cases involving related entities.
- **Least-privilege agents:** every tool is **read-only**. Agents cannot email, write to source systems, or change case status. Each agent runs under its own workload identity scoped to its MCP servers.
- **Network:** private endpoints only, no public ingress (internal app via App Gateway + WAF over VPN or ExpressRoute), and egress allow-listed to the model endpoint.
- **Data:** CMK encryption, PII/PHI redacted or tokenized before it reaches the LLM where possible, Purview lineage, and no prompt data retained by the provider.
- **Prompt-injection defense:** documents are treated as untrusted data (spotlighting/delimiting), tool outputs are schema-validated, and the Critic agent checks every claim.
- **Accountability:** a WORM audit log of every query, prompt, tool call, output, and human decision (retained for the statutory record period), plus "explain this flag" lineage from finding back to source row.
- **Language guardrail:** outputs use the terms "anomaly", "potential exception", and "requires verification". Words like "fraud" and "theft" are blocked in drafts until a supervisor approves a referral.

---

## 4. Build phases (production-ready, multi-user)

| Phase | Scope | Exit criteria |
|---|---|---|
| **0. Foundation (6 wks)** | Azure Gov landing zone, Entra/RBAC, network, Key Vault, CI/CD with security gates, ATO package started | Platform passes a StateRAMP control review |
| **1. Data + rules (8 wks)** | ERP AP/vendor ingestion; duplicate payment, split purchase, vendor-employee match, and exclusion-list rules; basic workbench case queue | Reproduces known historic findings; precision ≥ agreed target on a back-test |
| **2. Agents + HITL (8 wks)** | LangGraph orchestrator, Triage, Invoice, Vendor, Critic, and Workpaper agents; MCP servers; verification and referral gates; audit log | Eval suite green (groundedness ≥ 95%, zero uncited claims); red-team pass |
| **3. Expand domains (8 wks)** | Contracts/change orders (price inflation), P-card, grants/Medicaid; graph link analysis | Pilot with one audit team on a live engagement |
| **4. Scale & govern** | Feedback loop retraining, drift monitoring, all audit teams, oversight dashboard for the State Auditor | ATO granted; SLOs met (p95 case load < 3 s, 99.5% uptime) |

**Repo layout (greenfield `/Users/godson/workspace/data-analyst`)**
```
infra/            # Bicep/Terraform, policy-as-code
pipelines/        # ADF + Spark jobs: bronze→silver→gold
detection/        # rules/, models/, scoring/ (MLflow)
mcp_servers/      # ledger, contracts, vendor, docs (read-only)
agents/           # LangGraph graphs, prompts/, tools/, guardrails/
api/              # FastAPI: cases, dispositions, referrals, audit
web/              # Next.js auditor workbench
evals/            # golden cases, red-team prompts, bias tests
docs/             # threat model, model cards, SSP/ATO artifacts
```

---

## 5. Verification
- **Back-test:** run detection on 2–3 prior fiscal years and compare with findings the office has already confirmed (recall), then have auditors sample-review the top-N flags (precision).
- **Agent evals (CI):** golden case set; assert every claim has a source citation, no accusatory language before approval, and correct tool-permission denials.
- **Security tests:** pen test, prompt-injection corpus (malicious invoices and vendor names), RBAC tests (auditor A cannot open auditor B's case), and a check that the audit log is complete for every action.
- **User acceptance:** a pilot audit team works a real engagement end to end (flag → agent dossier → verification → supervisor referral) and records time saved and the false-positive rate.

## 6. Deliverable after approval
Publish the architecture diagram above as a polished, shareable diagram artifact (read the artifacts `diagrams` guide first), then scaffold the repo for Phase 0/1.
