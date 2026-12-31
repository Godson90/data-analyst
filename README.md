# State Audit Analytics

Fraud and improper-payment analytics for a State Auditor's office:
deterministic detection rules plus a secure case API. Findings use neutral,
non-accusatory language and always carry evidence ids.

See `docs/architecture.md` for the design and `docs/threat-model.md` for the threat model.

## Development

```
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
docker compose up -d db   # Postgres 17 on 127.0.0.1:5433
export DATABASE_URL=postgresql://audit:audit@127.0.0.1:5433/audit_test
.venv/bin/pytest -q
.venv/bin/ruff check .
```

## Container images

Each service has one non-root (UID 10001) image: `api`, `worker`, `mcp-ledger`, `mcp-vendor`, `mcp-docs` and `jobs` are targets of the root `Dockerfile`, and `web` is built from `web/Dockerfile`. CI builds, scans (Trivy) and SBOMs every image on every pull request. On `main` it pushes them to `ghcr.io/godson90/data-analyst-<target>` tagged `sha-<commit>`, attests provenance and SBOM, and lists each `name@sha256:digest` in the job summary; deployments use the digest only. To build and check one locally: `docker build --target api --build-arg GIT_SHA=$(git rev-parse HEAD) -t local/api . && tests/images/test_images.sh local/api` (for the web image: `docker build -t local/web web`).

## Database roles

Migration 0012 creates NOLOGIN group roles `mcp_reader` (read-only, narrow grants) and `app_runtime`
(DML, no DDL, append-only `audit_log`). Create logins with
`MCP_PW=... python -m scripts.provision_db_roles --login mcp_dev --member-of mcp_reader --password-env MCP_PW`.
The MCP servers read `MCP_DATABASE_URL` (the `mcp_reader` login); the API and worker keep `DATABASE_URL`.

## Run tokens (worker to MCP servers)

Each agent step gets its own ES256 run token naming the case, run, agent role and the role's tools,
with a token id. The worker signs; the MCP servers verify with public keys only and refuse a tool
the token does not list (`unauthorized: tool not allowed`) and any run that has finished
(`unauthorized: run finished`).

- Worker: `MCP_RUN_TOKEN_KEY_VAULT_KEY_ID` (versioned Azure Key Vault EC P-256 key id; signs with
  `DefaultAzureCredential`; to be used in pilot and prod) or, in dev and CI only,
  `MCP_RUN_TOKEN_SIGNING_KEY` (PEM private key). `MCP_RUN_TOKEN_TTL_SECONDS` sets the lifetime
  (default 900, at most 3600).
- MCP servers: `MCP_RUN_TOKEN_PUBLIC_KEYS`, JSON `{kid: public key PEM}`; two entries during a
  rotation. A server refuses to start if `MCP_RUN_TOKEN_SIGNING_KEY` is set in its environment.
- Dev key pair: `.venv/bin/python -m scripts.run_token_keys --out out/dev` writes the private key
  (mode 0600, never printed) and the public-key JSON, and prints the lines to set.
- Rotation: `docs/runbooks/run-token-rotation.md`.
- Hosted pilot (built, not deployed; you run every step): `docs/runbooks/pilot-deploy.md`.

## Run the workbench locally

Dev only. Each step runs from the repo root, in order:

```
# 0. Postgres (the API stores cases, audit log and source data there)
docker compose up -d db
export DATABASE_URL=postgresql://audit:audit@127.0.0.1:5433/audit
# 1. synthetic data
.venv/bin/python -m scripts.synth --out out/synth --docs-out out/docs   # --docs-out also writes invoice PDFs
#    (also writes generator_manifest.json and attestation.json; the loader refuses data without a passing
#    attestation. Re-check by hand: python -m scripts.attest_synthetic out/synth --docs out/docs)
# 2. detection run
.venv/bin/python -m detection.run --input out/synth --out out/runs
# 3. dev public key, user tokens and user list (the signing key is never written to disk)
.venv/bin/python -m scripts.dev_tokens --out out/dev
# 4. the API: migrates, loads DEV_INPUT_DIR into Postgres on first start (refuses if it is not
#    the data the run used), loads the invoice PDFs from DEV_DOCS_DIR (default out/docs, if it
#    has an index.csv) when the documents table is empty, seeds cases; any number of workers
#    may start together. To load documents by hand: python -m db.load_documents --url "$DATABASE_URL" --dir out/docs
APP_ENV=dev DEV_INPUT_DIR=out/synth DEV_JWT_PUBLIC_KEY="$(cat out/dev/dev_public.txt)" \
  DEV_USERS="$(cat out/dev/users.json)" .venv/bin/uvicorn api.main:dev_app --factory --port 8000 --workers 2
# 5. the web app
APP_ENV=dev API_BASE_URL=http://127.0.0.1:8000 DEV_TOKENS="$(cat out/dev/tokens.json)" npm run dev
# 6. the dossier worker: drafts dossiers and scans the audit chain. The scripted model is free and
#    needs no model endpoint; use MODEL_PROVIDER=foundry for the real model (billed).
APP_ENV=dev MODEL_PROVIDER=scripted AGENT_TOOLS=inprocess AUDIT_FULL_VERIFY_SECONDS=300 \
  .venv/bin/python -m agents.worker --url "$DATABASE_URL"
```

The dev users are two auditors, three supervisors and one QA reviewer. A referral needs two
sign-offs from supervisors other than the one who confirmed the case, so a supervisor-confirmed
case needs the third supervisor.

Tokens last 8 hours; rerun step 3 and restart both servers to refresh them. To start over with empty data:
`APP_ENV=dev .venv/bin/python -m db.reset --url "$DATABASE_URL"`. Cases are
assigned round-robin to the auditors in `DEV_USERS`.

The API workers do not scan the whole audit chain. One process does, and records the result in
`audit_verify_status`, which every API worker reads: run `python -m agents.worker --url "$DATABASE_URL"`
(scans every `AUDIT_FULL_VERIFY_SECONDS`) or
`python -m db.verify_audit --url "$DATABASE_URL" [--every SECONDS]` (once, or in a loop). A bad result
is sticky. `AUDIT_FULL_VERIFY_SECONDS` is required for the worker and for `prod_app`, with no default:
unset, empty, `0` or non-numeric is refused. Set `AUDIT_FULL_VERIFY_SECONDS=300` when you start the
worker. `prod_app` validates the value but never scans in the API process; only the worker (or
`db.verify_audit`) scans, and the API reads the stored status and reports "unverified" if the
worker's last run used a different interval. In development only, setting it for `dev_app` also scans
inside the API process.

### Model provider (Foundry)

Copy `.env.example` to `.env` and fill in your own values locally (never commit `.env`). `MODEL_PROVIDER` is
`foundry`, `replay`, `scripted` or `bedrock` (a Phase 3+ stub); tests and CI use `scripted` or `replay`
and need no secret. For `foundry` the Anthropic SDK's `AnthropicFoundry` client reads
`ANTHROPIC_FOUNDRY_API_KEY` plus `ANTHROPIC_FOUNDRY_RESOURCE` (or `ANTHROPIC_FOUNDRY_BASE_URL`).
Per-role deployments come from `FOUNDRY_DEPLOYMENT_<ROLE>`; spend limits from `AGENT_RUN_TOKEN_BUDGET`
(default 150000) and `AGENT_DAILY_TOKEN_CAP` (default 3000000 a day, UTC). Rate-limited (429) calls are
retried with backoff `FOUNDRY_MAX_RETRIES` times (default 8), so a low tokens-per-minute deployment
slows a run instead of failing it.

End-to-end check (local only, not in CI): `cd web && npx playwright install chromium && npm run e2e`. It needs `DATABASE_URL` (the server; it uses and resets the `audit_e2e` database there), builds its own
data in a temp dir and starts the API (8765) and web app (3765) itself, so stop other copies on those ports first.

## Running in pilot/prod

`api.main:prod_app` is fail-closed: it never migrates, seeds or loads files, and refuses to
start on any `DEV_*` variable, `APP_ENV` other than `pilot`/`prod`, a missing setting,
pending migrations (run `python -m db.migrate --url ...` first) or no data extract.
Tokens must be Entra ID tokens whose `amr` claim includes `mfa`.

Required environment: `APP_ENV` (`pilot` or `prod`), `DATABASE_URL`, `ENTRA_TENANT_ID`,
`ENTRA_API_AUDIENCE`, `WEB_ORIGIN` (one explicit origin), `AUDIT_FULL_VERIFY_SECONDS`,
`USER_DIRECTORY_JSON` (user directory JSON).

```
uvicorn api.main:prod_app --factory
```

The worker (`python -m agents.worker --url ...`) needs `APP_ENV` set (`dev`, `pilot` or
`prod`). In pilot/prod it also needs `MCP_RUN_TOKEN_KEY_VAULT_KEY_ID` and refuses
`MCP_RUN_TOKEN_SIGNING_KEY` and any `DEV_*` variable. Tool servers refuse both signing
settings.
