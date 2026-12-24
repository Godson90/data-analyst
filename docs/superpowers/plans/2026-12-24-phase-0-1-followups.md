# Phase 0/1 follow-ups (deferred review findings)

Collected from the per-task reviews and the final whole-branch review. The final review triaged each item: these were left deferred; the six promoted items were fixed in 7831000, 5840925 and 3e8c774.

## Deferred minor findings

- Task 1: minor (deferred): Finding doesn't enforce Decimal/cents on amount_at_risk
- Task 1: minor (deferred): money() accepts float at runtime
- Task 1: minor (deferred): evidence_ids not validated (list/empty string/comma collision)
- Task 1: minor (deferred): test coverage of score bounds 0/1
- Task 1: minor (deferred): .gitignore add !.env.example, *.pem, *.key
- Task 1: minor (deferred): CI actions pinned by tag not SHA
- Task 1: minor (deferred): pytest --import-mode=importlib for duplicate basenames
- Task 1: minor (deferred): BANNED contains stem 'embezzle' (doc only)
- Task 1: minor (deferred): gitleaks tarball not checksum-verified
- Task 1: minor (deferred): kickback inflections beyond kickbacks
- Task 2: minor (deferred): background synth may create unlabeled split/dup hits (precision noise); later rule tests could assert zero extras
- Task 2: minor (deferred): synth SPLIT amounts summed as float
- Task 2: minor (deferred): norm_invoice("INVOICE123") -> "OICE123" (strip INV blindly)
- Task 2: minor (deferred): CLI lacks --n-payments; main() untested; column order implicit
- Task 3: minor (deferred): near-invoice grouping non-transitive (comment requested in fix)
- Task 3: minor (deferred): edit-distance≤1 over-matches short/sequential invoices — consider min length
- Task 3: minor (deferred): missing tests: input not mutated, 90-day boundary, near-pass window, dup+reversal of one copy
- Task 3: minor (deferred): rules/__init__ import ordering, RULE_FUNC indirection
- Task 3: minor (deferred): reversal matching ignores dates
- Task 4: minor (deferred): greedy first-date anchoring can miss a split (unrelated small payment anchors cluster) — recall hole from controller ruling; final review should decide sliding-window fix
- Task 4: minor (deferred): groupby drops null vendor_id/agency rows (dropna default)
- Task 4: minor (deferred): null-cardholder tests use None not NaN; unused loop var; sentinel collision negligible
- Task 5: minor (deferred): EXCL_MATCH emits nothing when no payments after excluded_on (excluded vendor still active not surfaced)
- Task 5: minor (deferred): name match with differing TINs labelled "name-only"; could say TIN differs / lower score
- Task 5: minor (deferred): reason uses raw column names; missing multi-employee / multi-exclusion tests
- Task 6: minor (deferred): hash inputs before running rules; include column names in hash
- Task 6: minor (deferred): load_inputs keep_default_na turns literal "NA"/"null" strings into NaN
- Task 6: minor (deferred): CLI doesn't catch SchemaError → traceback
- Task 6: minor (deferred): partial run dir on write failure (write temp + rename)
- Task 6: minor (deferred): tests: finding_id column, custom-rule version fallback, zero findings; code_version lacks dirty flag
- Task 7: minor (deferred): secret-key guard exact names only (access_token/client_secret/api_key pass) — SECURITY, final review should strongly consider
- Task 7: minor (deferred): _resume coerces non-int seq; verify not under lock (possible false alarm during concurrent append)
- Task 7: minor (deferred): allow_nan default; non-str actor/action/target; mixed key types TypeError; no dir fsync; whole-file read
- Task 7: minor (deferred): head() after garbled tail returns hash of garbage line — don't anchor until valid append
- Task 8: minor (deferred): unauthenticated callers can bloat audit log via long path targets — cap/hash
- Task 8: minor (deferred): small timing diff hidden vs missing; unknown routes not audited; 500s may lack no-store
- Task 8: minor (deferred): no JWT leeway; JWKS failure path untested; _newest_run string compare; dev_app relative path; CaseNotFound uncaught; conftest imports; role check only at API layer
- Task 8: minor (deferred): audit append failure on non-mutating paths → bare 500 (fails closed); failure tests don't check body
- Task 8: minor (deferred): 409/422 audit from_state read pre-lock (stale under concurrency)
- Task 9: minor (deferred): formatMoney throw in render crashes whole queue — per-row fallback or error.tsx
- Task 9: minor (deferred): ".." id → /cases/.. normalizes to API root with token — reject dot-segment ids
- Task 9: minor (deferred): test naming/coverage; boilerplate README/svgs; shadcn in dependencies; next/font needs network; score render
- Task 9: minor (deferred): CI web job has no lint step
- Task 10: minor (deferred): README zone names wrong; retentionDays bounds missing in main.bicep; prefix lacks pattern; diag preview API comment; LAW public ingestion (AMPLS post-ATO)

## Must-do before ATO (from final review)

- Pin GitHub Actions by commit SHA; checksum-verify the gitleaks download.
- Close Log Analytics public ingestion/query (AMPLS); add customer-managed keys.
- Make the audit-log secret-key guard substring/normalized before logging agent tool calls or prompts.
- Lock transitive Python dependencies with hashes (uv or pip-tools).

## Phase 2 recommendations (from final review)

1. Stable finding identity: key cases on (rule, entity relationship); keep evidence as a versioned attachment; carry dispositions across runs.
2. Persist the case store in the same transaction as the audit write; ship audit lines and periodic head() anchors to the WORM container; run verify(expected_head) at startup.
3. Replace DEV_BEARER_TOKEN with Entra MSAL per-user sessions (Azure Gov authority); refuse to start in production with DEV_BEARER_TOKEN set.
4. Add a "debarred vendor still active" finding (EXCL_MATCH with no qualifying payments).
5. Back-test precision on real historical AP data before Phase 1 exit; tune near-invoice and split rules.
6. Consider adjacent-transposition matching for near-duplicate invoices.
