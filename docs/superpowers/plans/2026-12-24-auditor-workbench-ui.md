# Auditor Workbench UI Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn the read-only Phase 1 case queue into a full case-working tool with dashboards and analytics: a dark, dense, keyboard-first SaaS UI, backed by a few audited API additions.

**Architecture:**
- **FastAPI** gains evidence lookup (from the run's verified input data), notes, reassignment, stats, an audit-log read, `/me` and `/users`. Every endpoint is role-checked and audited like the existing ones.
- **Next.js** keeps the token server-side. Server Components read through a typed client, and mutations go through server actions.
- **The client side** adds the interactive layer: charts, ⌘K, optimistic actions with a 5 s undo, and keyboard navigation.

**Tech Stack:**
- Python 3.12, FastAPI, pandas, pytest.
- Next.js 16.5 / React 19, Tailwind 4, shadcn/ui: `sidebar`, `chart` (Recharts), `command` (cmdk), `sonner`, `dialog`, `tooltip`, `dropdown-menu`, `tabs`, `skeleton`, `input`, `select`.
- `next-themes`, Vitest + Testing Library, `@playwright/test`.

**Spec:** `docs/superpowers/specs/2026-12-24-auditor-workbench-ui-design.md` (approved). The approved mockup is `.superpowers/brainstorm/54480-1798144379/content/combined-v2.html`; implementers of Tasks 5–8 open it.

## Global Constraints

These are copied from the spec and the Phase 0/1 constraints, which still apply:

- **Token handling:** the browser never holds a bearer token. Tokens stay server-side (Next.js server actions or route handlers only). No client-side `fetch` to the API.
- **Permissions:** no action may skip the API's checks or the audit log. The UI hides controls the caller can't use, but the API enforces everything.
- **Visibility:** an invisible case gets the same 404 as an unknown one, and new endpoints follow suit. Audit targets go through `audit_target()`.
- **Wording:**
  - No accusatory words in system-generated text. These are banned: fraud, fraudulent, theft, stolen, embezzle*, kickback, criminal.
  - Use "potential exception" and "requires verification".
  - The neutral banner ("Flags are anomalies that require auditor verification. They are not findings of wrongdoing.") stays on case pages.
- **Money:**
  - Money is never a JS float. Amounts travel as decimal strings and are formatted with string arithmetic.
  - Totals are computed server-side with `Decimal` and returned as strings with 2 decimal places.
- **No fake history:** only "Amount at risk" gets a trend line (exposure by payment month), and no other card shows a delta.
- **Roles:**
  - read: auditor, supervisor, oversight;
  - read all: supervisor, oversight;
  - disposition: assigned auditor, or supervisor;
  - reassign: supervisor only;
  - notes: written by the assignee or a supervisor;
  - data_steward and admin get no case access.
- **Evidence:** values of bank_account, address or phone, and employee names, are never shown. Only the names of matched fields appear.
- **Dev mode:**
  - Dev-only features (user switcher, `DEV_TOKENS`) render and work only when `APP_ENV=dev`.
  - Outside dev, the user-switch cookie is ignored.
- **Dependencies:** pin all new dependency versions, keep `npm audit --audit-level=high` at 0 and `pip-audit` clean, and run `ruff` clean.
- **Git hygiene:**
  - Never stage the repo-root `package.json`, `package-lock.json` or `.mcp.json`, or anything in `.playwright-mcp/`.
  - Stage by explicit path.
  - Never push or switch branches. Work on `feat/workbench-ui`.
- **Layout:** desktop-first, and it must not break at a 1280 px width. Below 640 px it gets the mobile layout from Task 10, with no horizontal page scroll at 390 px. WCAG AA contrast in both themes. Keyboard shortcuts never fire while focus is in an input, textarea or contenteditable element.

## Review Focus

1. **API down or returning 5xx for one panel:** that panel shows its error state, and the rest of the page renders. Test in Task 6.
2. **Token expired mid-session (API returns 401):** the page shows "Your session has expired; reload to sign in again". It must not crash or loop. Test in Task 5.
3. **Another user changed the case during the undo window (API returns 409):** the UI rolls back and the toast shows the API's message. Test in Task 8.
4. **Hostile text in notes or reasons** (`<img src=x onerror=…>`, long unbroken strings): rendered as inert text, wrapping without breaking the layout. Test in Task 8.
5. **A malformed money string from the API:** shows "—" instead of throwing. This fixes the deferred `formatMoney` crash. Test in Task 5.

---

## File structure

```
api/
  evidence.py      NEW  verify_inputs, EvidenceIndex (payments, matching fields, primary agency)
  users.py         NEW  UserInfo, UserDirectory (DEV_USERS)
  stats.py         NEW  compute_stats(cases, evidence) -> dict
  cases.py         MOD  Case.notes; CaseStore.add_note, CaseStore.reassign
  audit.py         MOD  AuditLog.read(limit, before)
  main.py          MOD  create_app(..., evidence=None, users=None); new routes; dev_app wiring
detection/run.py   MOD  rename _hash_frame -> hash_frame (public)
scripts/dev_tokens.py  NEW  keypair + tokens for DEV_USERS -> out/dev/
tests/api/test_evidence.py, test_users.py, test_stats.py, test_workbench_api.py   NEW
web/
  lib/api.ts         NEW  typed server-only client for every endpoint (replaces fetch helpers in cases.ts)
  lib/session.ts     MOD  getSession(): token chosen by dev cookie in dev, else DEV_BEARER_TOKEN
  lib/format.ts      NEW  shortId, safeMoney, stateLabel, timeAgo (moved/added)
  lib/queue.ts       NEW  pure filter/sort/saved-view helpers
  lib/pending.ts     NEW  pending-action store (undo window) — client
  app/(app)/layout.tsx           shell: sidebar, header, ⌘K, theme, toaster, dev switcher
  app/(app)/page.tsx             dashboard
  app/(app)/queue/page.tsx       My queue
  app/(app)/cases/page.tsx       All cases
  app/(app)/cases/[id]/page.tsx  case workspace
  app/(app)/referrals/page.tsx, analytics/page.tsx, vendors/page.tsx, vendors/[id]/page.tsx, audit/page.tsx
  app/actions.ts                 server actions (disposition, referral, note, assign, switchDevUser)
  components/shell/*, components/dashboard/*, components/queue/*, components/case/*
  e2e/workbench.spec.ts, playwright.config.ts
```

The old `app/page.tsx` and `app/cases/[id]/page.tsx` move under the `(app)` route group. `components/flag-banner.tsx` is kept and restyled.

---

### Task 1: Evidence index and input verification

**Files:**
- Create: `api/evidence.py`, `tests/api/test_evidence.py`
- Modify: `detection/run.py`: rename `_hash_frame` to `hash_frame` and update its call sites.

**Interfaces:**
- Consumes:
  - `detection.run.load_inputs(input_dir: Path) -> dict[str, pd.DataFrame]`. Keys are `payments`, `vendors`, `employees`, `exclusions`; frames are validated, dates parsed.
  - `detection.run.hash_frame(df) -> str`.
  - `detection.normalize.norm_text`, `norm_digits`.
  - `detection.models.Finding`.
- Produces:
  - `class InputMismatch(RuntimeError)`.
  - `verify_inputs(inputs: dict[str, pd.DataFrame], manifest: dict) -> None`. Raises `InputMismatch` naming every key whose `hash_frame` differs from `manifest["input_sha256"][key]`, or that is missing on either side.
  - `class EvidenceIndex(inputs: dict[str, pd.DataFrame])` with:
    - `evidence(finding) -> dict`
    - `primary_agency(finding) -> str`
    - `payment_months(finding) -> list[str]`, the `YYYY-MM` of each evidence payment's `pay_date`, sorted
    - `vendor_name(vendor_id) -> str | None`
  - `evidence()` returns exactly these keys:
    ```
    {"payments": [ {payment_id, pay_date, invoice_no, invoice_date, amount, agency, po_id, cardholder_id} ],
     "matching_fields": [str],
     "vendor": {"vendor_id", "name"} | None,
     "employee": {"employee_id"} | None,
     "exclusion": {"source", "listed_name", "basis": "tin" | "name"} | None}
    ```
    - Dates are ISO `YYYY-MM-DD` strings.
    - `amount` is a decimal string with 2 decimal places.
    - Nulls are `None`.
    - Payments are ordered by `pay_date`, then `payment_id`.
    - Evidence ids that aren't found in the inputs are skipped. They must not raise.

Evidence id forms, from the rules:
- a bare payment id;
- `vendor:{id}`;
- `employee:{id}`;
- `exclusion:{source}:{row_index}`. Split it with `rsplit(":", 1)`; the row index is the position in the loaded exclusions frame.

`matching_fields`:
- **Payment rules:** the names among `("vendor_id","invoice_no","amount","po_id","cardholder_id","agency")` whose values are non-null and identical across **all** evidence payments, when there are 2 or more.
- **VEND_EMP:** the names among `("address","bank_account","phone")` where the normalized vendor value equals the employee's. Use `norm_text` for address and `norm_digits` for bank_account and phone.
- **EXCL_MATCH:** `basis` is `"tin"` when `norm_digits` of the vendor TIN equals that of the exclusion TIN (both non-null), otherwise `"name"`. `matching_fields` is `[basis]`.

`primary_agency`: the agency with the most evidence payments, ties broken alphabetically. If the finding has no payment evidence, return `"—"`.

- [ ] **Step 1: Write failing tests** in `tests/api/test_evidence.py`, using small hand-built frames:
  - `test_verify_inputs_passes_on_same_frames`: `manifest = {"input_sha256": {k: hash_frame(v) for k, v in inputs.items()}}`. No raise.
  - `test_verify_inputs_names_each_mismatched_key`: change one payment amount → `InputMismatch` whose message contains `"payments"` and not `"vendors"`.
  - `test_verify_inputs_missing_key_is_mismatch`: drop `exclusions` from the manifest → raises, and the message contains `"exclusions"`.
  - `test_duplicate_payment_evidence_and_matching_fields`: 3 payments with the same invoice and amount, different dates and the same vendor.
    - `[p["payment_id"] for p in ev["payments"]]` is in date order.
    - `ev["matching_fields"] == ["vendor_id","invoice_no","amount"]`, in the tuple's order and only the identical ones.
    - `ev["payments"][0]["amount"] == "4021.96"`.
  - `test_vendor_employee_matching_fields_names_only`: the vendor and employee share a bank account written with different punctuation.
    - `ev["matching_fields"] == ["bank_account"]`.
    - `ev["employee"] == {"employee_id": "E1"}`.
    - The bank-account value and the employee name appear nowhere in `json.dumps(ev)`.
  - `test_exclusion_basis_tin_vs_name`: one finding matched on TIN gives `basis == "tin"`; one matched only on name gives `"name"`. `listed_name` is the exclusion row's name.
  - `test_unknown_evidence_ids_are_skipped`: evidence `("P404", "vendor:V404")` → `payments == []`, `vendor is None`. No raise.
  - `test_primary_agency_majority_then_alpha`: agencies `[DOT, DHS, DHS]` → `"DHS"`; `[DOT, DHS]` → `"DHS"`; no payments → `"—"`.
  - `test_payment_months`: dates 2026-03-04 and 2026-04-01 → `["2026-03","2026-04"]`.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/api/test_evidence.py -q`. Expected: FAIL, `ModuleNotFoundError: api.evidence`.
- [ ] **Step 3: Implement** `api/evidence.py` as specified, and rename `hash_frame` in `detection/run.py`. Build dict lookups once in `__init__`, keyed by payment_id, vendor_id and employee_id.
- [ ] **Step 4: Run** `.venv/bin/pytest -q && .venv/bin/ruff check .`. Expected: all pass, including the existing tests after the rename.
- [ ] **Step 5: Commit** `api/evidence.py tests/api/test_evidence.py detection/run.py` (plus any test file touched by the rename) with the message `feat(api): evidence index with input-hash verification`.

---

### Task 2: Notes, users, evidence, `/me` and `/users` endpoints

**Files:**
- Create: `api/users.py`, `tests/api/test_users.py`, `tests/api/test_workbench_api.py`
- Modify: `api/cases.py`, `api/main.py`

**Interfaces:**
- Consumes: `EvidenceIndex` from Task 1, plus the existing `respond`, `forbidden`, `audit_change`, `_can_read`, `Caller` and `NOT_FOUND` from `api/main.py`.
- Produces:
  - `api/users.py`:
    - `@dataclass(frozen=True) class UserInfo(user_id: str, display_name: str, roles: frozenset[str])`.
    - `class UserDirectory(users: dict[str, UserInfo])` with:
      - `from_json(raw: str) -> UserDirectory`, a classmethod. The format is `{"auditor-1": {"display_name": "Dana R.", "roles": ["auditor"]}}`; it raises `ValueError` on a bad shape.
      - `display_name(user_id) -> str`, falling back to `user_id`.
      - `auditors() -> list[str]`, sorted ids holding the `auditor` role.
      - `all() -> list[UserInfo]`.
  - `api/cases.py`:
    - `Case.notes: list[dict]`, default empty. Each note is `{"author", "created_at" (ISO UTC), "text"}`.
    - `CaseStore.add_note(case_id, author, text, audit: AuditHook | None = None) -> Case`. The audit hook runs inside the lock before the append, the same pattern as `disposition`. It raises `CaseNotFound`.
  - `create_app(store, audit, verifier, *, evidence: EvidenceIndex | None = None, users: UserDirectory | None = None)`. `users=None` means an empty directory.
  - `case_json(case, detail=True)` additionally returns `"notes": case.notes`.
  - Routes (all audited through `respond`/`audit_change`, with the action names below):

    | Route | Who | Behaviour | Audit action |
    |---|---|---|---|
    | `GET /me` | any authenticated caller | `{"user_id", "display_name", "roles": sorted}` | `read_me` |
    | `GET /users` | READ_ROLES, else 403 | `[{"user_id","display_name","roles"}]` sorted by id | `list_users` |
    | `GET /cases/{id}/evidence` | readers of the case (404 otherwise) | `EvidenceIndex.evidence(finding)`; if `evidence` is None, 503 `{"detail":"Evidence source not configured"}` | `read_evidence` |
    | `GET /cases/{id}/notes` | readers of the case | the notes list | `read_notes` |
    | `POST /cases/{id}/notes` | assignee auditor or supervisor; oversight 403; invisible 404 | body `NoteBody(text: str = Field(min_length=1, max_length=2000))`; text stripped, blank after strip → 422 `{"detail":"Note text is required"}`; returns the case detail | `add_note`, detail `{"note": text}` |

- [ ] **Step 1: Write failing tests.**
  - `tests/api/test_users.py`:
    - `test_from_json_and_lookup`;
    - `test_display_name_falls_back_to_id`;
    - `test_auditors_sorted_and_filtered`;
    - `test_from_json_rejects_bad_shape` (with `"roles": "auditor"`).
  - `tests/api/test_workbench_api.py`, using the conftest fixtures. Add a fixture `client_ev` that builds `create_app(..., evidence=EvidenceIndex(inputs), users=UserDirectory.from_json(...))` over frames whose payment ids match the conftest findings' `pay-1a`/`pay-1b`.
    - `test_me_returns_display_name_and_roles`.
    - `test_users_forbidden_for_data_steward` → 403.
    - `test_evidence_visible_to_assignee`: 200 with `payments` length 2.
    - `test_evidence_invisible_case_is_404_for_other_auditor`.
    - `test_evidence_503_when_not_configured`, using the plain `client`.
    - `test_add_note_by_assignee_then_listed`: POST 200, then GET returns one note with author `auditor-1`, and the audit's last record has action `add_note` and `detail["note"] == text`.
    - `test_note_blank_after_strip_is_422`; `test_note_over_2000_chars_is_422`.
    - `test_oversight_cannot_add_note` → 403; `test_other_auditor_note_is_404`.
    - `test_note_audit_failure_vetoes_note`: monkeypatch `audit.append` to raise on `add_note` → 500, and GET notes is still empty.
    - `test_case_detail_includes_notes`.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/api/test_users.py tests/api/test_workbench_api.py -q`. Expected: FAIL (imports and routes missing).
- [ ] **Step 3: Implement** `api/users.py`, `Case.notes` and `add_note`, and the five routes with `NoteBody` in `api/main.py`.
- [ ] **Step 4: Run** `.venv/bin/pytest -q && .venv/bin/ruff check .`. Expected: all pass.
- [ ] **Step 5: Commit** with the message `feat(api): notes, evidence, users and me endpoints`.

---

### Task 3: Reassignment, stats and audit-log read

**Files:**
- Create: `api/stats.py`, `tests/api/test_stats.py`
- Modify: `api/cases.py`, `api/audit.py`, `api/main.py`, `tests/api/test_workbench_api.py`, `tests/api/test_audit.py`

**Interfaces:**
- Consumes: `EvidenceIndex.primary_agency`, `payment_months`, `vendor_name` (Task 1); `UserDirectory.auditors`, `display_name` (Task 2).
- Produces:
  - `CaseStore.reassign(case_id, assignee: str, actor: str, audit: AuditHook | None = None) -> Case`.
    - It replaces `assignees` with `{assignee}`.
    - It appends a history entry `{"ts", "actor", "event": "assignment", "from": sorted(old), "to": assignee}`. Existing state-change entries stay unchanged and have no `event` key.
  - `AuditLog.read(limit: int = 50, before: int | None = None) -> list[dict]`: records newest first, with `seq < before` when `before` is given, `1 <= limit <= 200`.
  - `api/stats.py: compute_stats(cases: list[Case], evidence: EvidenceIndex | None) -> dict`, returning exactly:
    ```
    {"totals": {"amount_at_risk": str, "cases": int,
                "by_state": {<all five CaseState values>: int},
                "confirm_rate": float | None, "referrals_approved": int, "awaiting_referral": int},
     "by_rule":     [{"rule_id", "count", "amount": str}],              # amount desc
     "top_vendors": [{"vendor_id", "name": str | None, "count", "amount": str}],  # top 10, amount desc
     "agency_rule": [{"agency", "rule_id", "count", "amount": str}],
     "monthly":     [{"month": "YYYY-MM", "amount": str}]}               # month asc
    ```
    Definitions (spec Clarification 5):
    - `amount_at_risk` sums `open` and `needs_follow_up` cases.
    - `confirm_rate = (confirmed + referral_approved) / (confirmed + referral_approved + not_an_exception)`, rounded to 4 places. It is `None` when the divisor is 0.
    - `referrals_approved` counts `referral_approved`; `awaiting_referral` counts `confirmed`.
    - **"Flagged exposure"** (`by_rule`, `top_vendors`, `agency_rule`, `monthly`) sums every case **except** `not_an_exception`.
    - The vendor is `finding.entity_key`. The agency is `primary_agency`, or `"—"` when `evidence` is None.
    - `monthly` puts each finding's full amount in the month of its **earliest** evidence payment. Findings without payments are left out.
    - All amounts are `Decimal`, quantized to `0.01`, and returned as `str`.
  - Routes:

    | Route | Who | Behaviour | Audit action |
    |---|---|---|---|
    | `POST /cases/{id}/assignment` | supervisor only (others 403; unknown id 404) | body `AssignBody(assignee: str)`; assignee not in `users.auditors()` → 422 `{"detail":"Unknown auditor"}`; returns the case detail | `assignment`, detail `{"from": [...], "to": assignee}` via `audit_change` |
    | `GET /stats` | READ_ROLES | `compute_stats` over the caller's **visible** cases | `read_stats` |
    | `GET /audit?limit=50&before=` | supervisor or oversight, else 403 | `{"records": AuditLog.read(...), "verified": bool}` from `verify()[0]`; bad `limit` → 422 | `read_audit` (written **after** reading, so it never appears in its own page) |

- [ ] **Step 1: Write failing tests.**
  - `tests/api/test_stats.py`, building `Case` objects directly:
    - `test_amount_at_risk_only_open_and_follow_up`: open 10.00, follow-up 5.50, confirmed 7.00, dismissed 3.00 → `"15.50"`.
    - `test_confirm_rate_and_none_when_no_decisions`: 2 confirmed, 1 referral, 1 dismissed → `0.75`; all open → `None`.
    - `test_by_state_has_all_five_keys`.
    - `test_flagged_exposure_excludes_dismissed`.
    - `test_top_vendors_limited_to_10_sorted_desc`.
    - `test_agency_dash_without_evidence_index`.
    - `test_monthly_uses_earliest_payment_month`.
    - `test_amounts_are_two_decimal_strings`: `"0.10" + "0.20"` sums exactly to `"0.30"`.
  - `tests/api/test_audit.py`:
    - `test_read_newest_first_with_before_and_limit`;
    - `test_read_limit_bounds` (0 → ValueError, 201 → ValueError).
  - `tests/api/test_workbench_api.py`:
    - `test_supervisor_reassigns_and_old_assignee_loses_access`: after reassigning a1 to auditor-2, auditor-1 gets 404 and auditor-2 gets 200. The history's last entry has `event == "assignment"`.
    - `test_auditor_cannot_reassign` → 403.
    - `test_reassign_to_unknown_user_is_422`, and the assignees are unchanged.
    - `test_stats_scoped_to_visible_cases`: auditor-1's `totals.cases` == 2, and a supervisor's == 3.
    - `test_audit_read_supervisor_only`: auditor → 403; oversight → 200 with `verified is True`.
    - `test_audit_read_does_not_include_its_own_record`.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/api -q`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement** as specified.
- [ ] **Step 4: Run** `.venv/bin/pytest -q && .venv/bin/ruff check .`. Expected: all pass.
- [ ] **Step 5: Commit** with the message `feat(api): reassignment, stats and audit-log read`.

---

### Task 4: Dev wiring: input verification at startup, users, and token script

**Files:**
- Create: `scripts/dev_tokens.py`, `tests/scripts/test_dev_tokens.py`
- Modify: `api/main.py` (`dev_app`), `tests/api/test_cases_api.py` (dev_app tests), `.gitignore` (confirm `out/` is covered), `README.md` (a "Run the workbench locally" section)

**Interfaces:**
- Consumes: `verify_inputs`, `EvidenceIndex` (Task 1); `UserDirectory` (Task 2); `detection.run.load_inputs`.
- Produces:
  - `dev_app()` additionally:
    - requires `DEV_INPUT_DIR`. It loads it with `load_inputs`, reads the chosen run's `manifest.json`, and calls `verify_inputs`. On `InputMismatch` it raises `RuntimeError("DEV_INPUT_DIR does not match the detection run: …")`.
    - builds `EvidenceIndex`.
    - reads `DEV_USERS`, defaulting to the four dev users below. Cases are still assigned round-robin to `users.auditors()`.
  - `scripts/dev_tokens.py`: `main(argv) -> int`, run as `python -m scripts.dev_tokens --out out/dev`.
    - It writes `out/dev/dev_public.txt` (PEM; the `.txt` name avoids key-file scanners), `out/dev/tokens.json` (`{user_id: jwt}`) and `out/dev/users.json` (the `DEV_USERS` content).
    - Tokens are RS256 and valid for 8 hours. Claims: `sub` = `oid` = user_id, `scp` = `"access_as_user"`, `roles` from users, `aud` = `api://state-audit-dev`, `iss` = `https://dev.local/issuer`.
    - It never prints the private key, and the private key is not written to disk.
  - Default `DEV_USERS`:
    ```
    {"auditor-1": {"display_name": "Dana Reyes", "roles": ["auditor"]},
     "auditor-2": {"display_name": "Sam Okafor", "roles": ["auditor"]},
     "supervisor-1": {"display_name": "Priya Nair", "roles": ["supervisor"]},
     "supervisor-2": {"display_name": "Lee Chen", "roles": ["supervisor"]}}
    ```

- [ ] **Step 1: Write failing tests.**
  - `test_dev_app_refuses_mismatched_inputs`: build a run from synth data, then alter one payment in the input dir → `RuntimeError` matching `"does not match"`.
  - `test_dev_app_requires_input_dir`.
  - `test_dev_app_serves_evidence`: TestClient plus a token from `dev_tokens` output → `/cases/{id}/evidence` returns 200.
  - `test_dev_tokens_writes_files_and_tokens_verify`: decode each token with the written public key; claims are as above, and `exp - iat == 28800`.
  - `test_dev_tokens_never_writes_private_key`: no file in `out/dev` contains `"PRIVATE KEY"`.

  Use `tmp_path` and `monkeypatch.chdir`; nothing is written into the repo.
- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement**, and add the README section, which runs these in order:
  1. `python -m scripts.synth --out out/synth`
  2. `python -m detection.run --input out/synth --out out/runs`
  3. `python -m scripts.dev_tokens --out out/dev`
  4. the API: `APP_ENV=dev DEV_INPUT_DIR=out/synth DEV_JWT_PUBLIC_KEY="$(cat out/dev/dev_public.txt)" DEV_USERS="$(cat out/dev/users.json)" uvicorn api.main:dev_app --factory --port 8000`
  5. the web app: `APP_ENV=dev API_BASE_URL=http://127.0.0.1:8000 DEV_TOKENS="$(cat out/dev/tokens.json)" npm run dev`
- [ ] **Step 4: Run** `.venv/bin/pytest -q && .venv/bin/ruff check .`. Expected: all pass.
- [ ] **Step 5: Commit** with the message `feat(dev): verified evidence source, dev users and token script`.

---

### Task 5: Web foundation: shell, theme, session, API client, formatting

**Files:**
- Create: `web/lib/api.ts`, `web/lib/format.ts`, `web/lib/format.test.ts`, `web/lib/session.test.ts`, `web/app/(app)/layout.tsx`, `web/components/shell/{app-sidebar,header,dev-user-switcher,theme-toggle}.tsx`, `web/app/actions.ts` (only `switchDevUser` in this task)
- Modify: `web/lib/session.ts`, `web/lib/cases.ts` (move `formatMoney` and `stateLabel` into `format.ts`, keeping the tests), `web/app/layout.tsx`, `web/app/globals.css`, `web/package.json`, `web/vitest.config.*` (jsdom for component tests), `.github/workflows/ci.yml` only if new scripts need it
- Move: `web/app/page.tsx` → `web/app/(app)/page.tsx` (a placeholder until Task 6); `web/app/cases/[id]` → `web/app/(app)/cases/[id]`

**Interfaces:**
- Consumes: the API from Tasks 2–3.
- Produces:
  - `lib/session.ts` (`server-only`): `getSession(): Promise<{ apiBase: string; token: string; devUser: string | null } | null>`.
    - When `APP_ENV === "dev"` and `DEV_TOKENS` is set, the token is `DEV_TOKENS[cookie "dev_user"]`, falling back to the first key.
    - Otherwise it uses `DEV_BEARER_TOKEN`, and the cookie is ignored.
    - It returns `null` when unconfigured.
  - `lib/api.ts` (`server-only`):
    - Typed functions: `getMe`, `listUsers`, `listCases`, `getCase`, `getEvidence`, `getNotes`, `getStats`, `getAudit(before?)`, and mutations `postDisposition(id, state, reason)`, `postReferral(id)`, `postNote(id, text)`, `postAssignment(id, assignee)`.
    - Each throws `ApiError(status, detail?: string)`; `detail` is the API's message.
    - Types: `Me`, `UserInfo`, `CaseSummary`, `CaseDetail` (+ `notes`, `history`), `Evidence`, `Note`, `Stats`, `AuditPage`, mirroring Tasks 1–3 exactly.
    - The existing `fetchCase` id check (`/^[0-9a-f]{64}$/` → `ApiError(404)` without fetching) is kept for `getCase`/`getEvidence`/`getNotes`.
  - `lib/format.ts`:
    - `shortIds(ids: string[]): Map<string, string>` gives `AUD-` plus the first 6 uppercase hex characters; any colliding group gets 8 characters.
    - `safeMoney(s: string): string` returns `formatMoney(s)`, or `"—"` on a bad input.
    - `formatMoney` and `stateLabel` are moved here.
    - `timeAgo(iso: string, now?: Date): string`.
  - `app/actions.ts`:
    - `"use server"`.
    - `switchDevUser(userId: string)`: no-op unless `APP_ENV === "dev"` and `userId` is in `DEV_TOKENS`. It sets an httpOnly, sameSite=lax cookie `dev_user`, then `revalidatePath("/")`.
  - **Shell** (approved mockup, B + A):
    - Dark by default via `next-themes` (`defaultTheme="dark"`, class strategy), with an indigo accent token.
    - Sidebar sections: WORK (Dashboard, My queue with an open-count badge, All cases, Referrals) and INSIGHT (Analytics, Vendors, Audit log).
    - Items are hidden by role: no "All cases" or "Audit log" for auditors; oversight sees no "My queue".
    - The footer shows `display_name · Role`.
    - The header holds the ⌘K trigger placeholder (wired in Task 9), the theme toggle and the dev switcher (rendered only when `APP_ENV === "dev"`).
    - A `<Toaster />` (sonner) is mounted.
  - **Session failure UI:** if `getMe` throws `ApiError(401)`, the layout renders a full-page notice: "Your session has expired; reload to sign in again." When the session is unconfigured, it shows the existing configuration notice.

- [ ] **Step 1: Install** the shadcn components (`sidebar chart command sonner dialog tooltip dropdown-menu tabs skeleton input select`), plus `next-themes`, `@testing-library/react`, `@testing-library/user-event`, `jsdom` and `@playwright/test`, with exact versions pinned. Run `npm audit --audit-level=high`. Expected: 0 vulnerabilities.
- [ ] **Step 2: Write failing tests.**
  - `format.test.ts`:
    - `shortIds` gives `AUD-CDBB69` for `cdbb69…`.
    - Two ids sharing their first 6 hex characters both get 8 characters; an unrelated id keeps 6.
    - `safeMoney("abc") === "—"` and `safeMoney("4021.96") === "$4,021.96"`.
    - The existing `formatMoney` cases still pass.
    - `timeAgo` of 2 hours earlier is `"2h ago"`.
  - `session.test.ts` (mock `next/headers` cookies and env):
    - In dev, the cookie `auditor-2` selects that user's token.
    - An unknown cookie falls back to the first user.
    - Outside dev, the cookie is ignored and `DEV_BEARER_TOKEN` is used.
    - Unconfigured gives `null`.
  - `api.test.ts`:
    - A 409 with body `{"detail":"X"}` → `ApiError` with `status 409` and `detail "X"`.
    - A bad id → `ApiError(404)`, and `fetch` is not called.
    - The `Authorization` header is sent only from server code. The test asserts that `api.ts` imports `server-only`.
- [ ] **Step 3: Run** `cd web && npm test`. Expected: the new tests FAIL.
- [ ] **Step 4: Implement** the shell, session, client and format modules. Restyle `FlagBanner` to the mockup's ⓘ style, keeping the exact copy.
- [ ] **Step 5: Run** `npm test && npm run lint && npm run build`. Expected: all pass, and the build succeeds.
- [ ] **Step 6: Commit** with the message `feat(web): app shell, theme, dev session and typed API client`.

---

### Task 6: Dashboard and Analytics

**Files:**
- Create: `web/components/dashboard/{kpi-cards,state-donut,top-vendors,agency-heatmap,exposure-trend,attention-list,panel}.tsx`, `web/lib/charts.ts`, `web/lib/charts.test.ts`, `web/components/dashboard/panel.test.tsx`, `web/app/(app)/analytics/page.tsx`
- Modify: `web/app/(app)/page.tsx`

**Interfaces:**
- Consumes: `getMe`, `getStats`, `listCases` (Task 5); the `Stats` type.
- Produces:
  - `lib/charts.ts` (pure):
    - `donutData(byState) -> {state,label,count}[]`, in a fixed order: open, needs_follow_up, confirmed, referral_approved, not_an_exception.
    - `heatmapGrid(agencyRule) -> {agencies: string[], rules: string[], cells: Record<string, {amount: string, level: 0|1|2|3|4}>}`. The level is a quintile of the amount, compared as decimal strings converted to integer cents with `BigInt`, never floats. An empty cell is level 0.
    - `confirmRateLabel(rate: number | null) -> string` gives `"62%"`, or `"—"` for null.
    - `attention(cases, limit=5)` returns `open`/`needs_follow_up` cases ordered by score descending, then amount descending (BigInt cents).
    - `greeting(now: Date) -> "Good morning" | "Good afternoon" | "Good evening"`, with boundaries at 12:00 and 17:00.
  - `<Panel title error?>`: a card wrapper that renders the children, or an inline error ("This panel couldn't load. Other data is unaffected."). Each dashboard panel fetches inside its own async Server Component, wrapped in `Suspense` (with a skeleton) and an error boundary. One failure never blanks the page.
  - **Dashboard** (match the approved mockup):
    - Greeting: `{greeting}, {first name}`, then the summary "You have **N high-score cases** waiting and **M referrals** awaiting a supervisor". N counts cases with score ≥ 0.9 in open or follow-up states; M is `awaiting_referral`.
    - KPI cards: Amount at risk with the `monthly` trend line, Open cases (no delta), Confirm rate with a bar, Referrals approved "of X confirmed".
    - Donut, Top vendors (bars), Agency × rule heatmap, and "Needs your attention" (`attention()`, linking to cases).
    - Vendor and heatmap panels carry the subtitle "Flagged exposure; findings may overlap across rules".
    - Supervisors also get a "Team workload" card: open cases per auditor, from `listCases` and `listUsers`.
  - **Analytics** page: the same charts at larger size, a monthly exposure chart, and URL-param filters `rule`, `agency`, `vendor`.
    - The filters narrow the charts **client-side from `listCases` and the evidence-free fields only** (rule and vendor). The agency filter uses the `agency_rule` rows.
    - The "how it's computed" footnote cites the spec's definitions.

- [ ] **Step 1: Write failing tests.**
  - `charts.test.ts`:
    - `donutData` order and labels.
    - `heatmapGrid` levels from string amounts, with no float math: `"0.10"` and `"0.20"` compare correctly.
    - `confirmRateLabel(null) === "—"`.
    - `attention` ordering, with ties broken by amount using `"10.00"` versus `"9.99"`.
    - `greeting` at 11:59 / 12:00 / 17:00.
  - `panel.test.tsx`: a `<Panel>` whose child throws renders the error copy, and its sibling panel still renders. This is Review Focus 1.
- [ ] **Step 2: Run** `npm test`. Expected: FAIL.
- [ ] **Step 3: Implement** the panels and pages. Use the shadcn `chart` (Recharts) components for the donut, bars and trend, and a CSS grid for the heatmap.
- [ ] **Step 4: Run** `npm test && npm run lint && npm run build`. Expected: pass.
- [ ] **Step 5: Commit** with the message `feat(web): dashboard and analytics`.

---

### Task 7: Work queues, referrals and vendors

**Files:**
- Create: `web/lib/queue.ts`, `web/lib/queue.test.ts`, `web/lib/use-list-keys.ts`, `web/lib/use-list-keys.test.tsx`, `web/components/queue/{case-table,filters,saved-views}.tsx`, `web/app/(app)/queue/page.tsx`, `web/app/(app)/cases/page.tsx`, `web/app/(app)/referrals/page.tsx`, `web/app/(app)/vendors/page.tsx`, `web/app/(app)/vendors/[id]/page.tsx`

**Interfaces:**
- Consumes: `listCases`, `listUsers`, `getMe` (Task 5); `shortIds`, `safeMoney`, `stateLabel` (Task 5).
- Produces:
  - `lib/queue.ts` (pure):
    - `type QueueFilter = { q?: string; rules?: string[]; states?: string[]; minScore?: number; minAmount?: string; vendor?: string; assignee?: string }`.
    - `applyFilter(cases, f, shortIdMap)`. `q` matches the short id, the full id prefix, the vendor or the rule, case-insensitively. `minAmount` is compared with BigInt cents.
    - `sortCases(cases, key: "score"|"amount"|"rule"|"state"|"vendor", dir: "asc"|"desc")`. Amounts are sorted with BigInt cents, and the sort is stable.
    - `paginate(cases, page, size = 50)`.
    - `SavedViews`: `load(): SavedView[]`, `save(name, filter)`, `remove(name)` over `localStorage` key `workbench.savedViews`. The built-in default view is "High score, open" (`minScore 0.9`, `states ["open","needs_follow_up"]`).
  - `useListKeys({ count, onOpen })`:
    - J and K move a highlighted index (clamped), and Enter calls `onOpen(index)`.
    - It is ignored when `event.target` is an input, textarea, select or `[contenteditable]`.
    - The highlighted row gets `aria-selected` and is scrolled into view.
  - `<CaseTable>` (client component):
    - Columns: status dot, Case (short id · vendor), Rule, Amount at risk (right-aligned), Score, State pill, and Assignee on "All cases".
    - Clickable sortable headers, search plus filter controls synced to URL params, a saved-views dropdown, and 50 rows per page with pager controls.
    - An empty state: "No cases match these filters."
  - **Pages:**
    - My queue: the caller's assigned cases.
    - All cases: supervisor and oversight, with the assignee filter.
    - Referrals: two tabs, "Awaiting approval" (confirmed) and "Approved".
    - Vendors: ranked by flagged exposure, computed from `listCases` excluding `not_an_exception` with BigInt cents, and showing the vendor name from `getEvidence` only on the vendor detail page.
    - Vendor detail: that vendor's cases in `<CaseTable>`.
    - A direct visit to a page the role can't use gets a polite 403 page, mirroring the API.

- [ ] **Step 1: Write failing tests.**
  - `queue.test.ts`:
    - `q` matches `AUD-CDBB69`, case-insensitively.
    - `minAmount "100.00"` excludes `"99.99"`.
    - Sorting by amount puts `"10.00"` before `"9.99"` descending; the sort is stable for ties.
    - `paginate` with 120 items gives pages of 50/50/20.
    - SavedViews round-trips through a mocked localStorage, and the default view is present.
  - `use-list-keys.test.tsx`:
    - J/K move and clamp, and Enter opens.
    - Pressing J inside an `<input>` does nothing.
- [ ] **Step 2: Run** `npm test`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `npm test && npm run lint && npm run build`. Expected: pass.
- [ ] **Step 5: Commit** with the message `feat(web): case queues, referrals and vendors`.

---

### Task 8: Case workspace with actions, undo, evidence and notes

**Files:**
- Create: `web/lib/pending.ts`, `web/lib/pending.test.ts`, `web/components/case/{case-header,action-bar,dismiss-dialog,reassign-menu,evidence-table,notes-panel,timeline}.tsx`, `web/components/case/action-bar.test.tsx`, `web/components/case/notes-panel.test.tsx`
- Modify: `web/app/(app)/cases/[id]/page.tsx`, `web/app/actions.ts`

**Interfaces:**
- Consumes: `getCase`, `getEvidence`, `getNotes`, `listUsers`, `getMe` and the mutations (Task 5); `shortIds`, `safeMoney`, `timeAgo`.
- Produces:
  - `app/actions.ts` server actions:
    - `disposeCase(id, state, reason)`, `approveReferral(id)`, `addNote(id, text)`, `reassignCase(id, assignee)`.
    - Each returns `{ ok: true, case: CaseDetail } | { ok: false, status: number, message: string }`. `message` is the API's `detail`, falling back to "The change could not be saved."
    - Each calls `revalidatePath` for `/cases/{id}`, `/queue` and `/`.
  - `lib/pending.ts` (client): `createPendingStore({ delayMs = 5000, commit })` with:
    - `schedule(caseId, action) -> token`: optimistic, and commits after `delayMs`.
    - `undo(token)`.
    - `flushAll(): Promise<void>`: commits everything now; called on in-app navigation.
    - `pendingFor(caseId)`, which overrides fetched state while pending.
    - `hasPending()`.

    A commit failure rolls back the optimistic state and reports the `{status, message}`.
  - `<ActionBar case me onAction>`:
    - **Buttons:**
      - Confirm (C), Not an exception (D, opens `<DismissDialog>`), and Follow-up (F) appear only for transitions allowed from the current state (`open` → all three; `needs_follow_up` → confirm or dismiss; otherwise none).
      - Approve referral appears for supervisors on `confirmed` cases. It is **disabled with a tooltip** reading "You confirmed this case; another supervisor must approve the referral" when `me.user_id === case.confirmed_by`.
      - Reassign appears for supervisors and lists `listUsers` auditors.
    - **Hiding:** buttons are hidden when the role can't act (oversight, or an auditor not assigned).
    - **Shortcuts:** C, D and F work only when the button is shown and focus is not in a text field.
    - **Flow:** the action is optimistic, followed by a toast `"{Action} · Undo"` for 5 s. On commit failure the state rolls back and an error toast shows the message.
  - `<DismissDialog>`: a reason textarea (max 2000). The submit button is disabled while the text trimmed is empty, with the hint "A reason is required to mark a case as not an exception".
  - `<EvidenceTable evidence>`:
    - Payment rows with Payment, Date, Invoice, Amount, Agency, PO and Cardholder columns. Cells whose field is in `matching_fields` get the amber highlight.
    - For VEND_EMP: "Vendor {id} · {name} shares {fields} with employee {employee_id}". Field names only.
    - For EXCL_MATCH: "Listed on {source} as {listed_name} · matched on {TIN | name}".
    - If the evidence call fails, the panel shows the Panel error and the rest of the page renders.
  - `<NotesPanel>`:
    - A textarea plus a "Add note" button, saved via `addNote` with no undo; notes are additive and audited.
    - Notes are listed newest first with author display name and `timeAgo`.
    - Text renders as plain text with `whitespace-pre-wrap break-words`.
  - `<Timeline>`: merges `history` (state changes: "Confirmed by Dana Reyes"; assignment events: "Reassigned to Sam Okafor") with notes ("Note added") and the flag event ("Flagged by {rule_id} v{version}"), oldest first.
  - **Workspace layout** (mockup):
    - breadcrumb `My queue / AUD-XXXXXX`;
    - a plain-English title by rule: DUP_PAY "Potential duplicate payment", SPLIT_PO "Potential split purchase", VEND_EMP "Potential vendor–employee match", EXCL_MATCH "Potential excluded-party payment", with " · Vendor {entity_key}";
    - a meta line (state pill, rule and version, score, amount at risk, assignee display names);
    - the banner;
    - "Why this was flagged" (`case.reason`);
    - the full id with a copy button.

- [ ] **Step 1: Write failing tests.**
  - `pending.test.ts` (fake timers):
    - Commit is called once after 5000 ms.
    - Undo before then means commit is never called.
    - `flushAll` commits immediately.
    - A commit rejection rolls back `pendingFor` and surfaces the message. A 409 shows its message, per Review Focus 3.
  - `action-bar.test.tsx`:
    - An open case shows three buttons.
    - A supervisor who confirmed the case sees Approve referral disabled, with the exact tooltip copy.
    - Another supervisor sees it enabled.
    - Oversight sees no action buttons.
    - The dismiss submit is disabled for `"   "`.
    - Pressing C inside the dismiss textarea doesn't trigger confirm.
  - `notes-panel.test.tsx`:
    - The note `<img src=x onerror=alert(1)>` renders as literal text, and no `img` element exists (Review Focus 4).
    - A 3000-character unbroken string is within the `break-words` container.
- [ ] **Step 2: Run** `npm test`. Expected: FAIL.
- [ ] **Step 3: Implement.** Mount the pending store in the `(app)` layout. Flush on route change with the App Router navigation event, and add a `beforeunload` prompt while `hasPending()` is true.
- [ ] **Step 4: Run** `npm test && npm run lint && npm run build`. Expected: pass.
- [ ] **Step 5: Commit** with the message `feat(web): case workspace with actions, undo, evidence and notes`.

---

### Task 9: Command palette, audit log page and live freshness

**Files:**
- Create: `web/components/shell/command-palette.tsx`, `web/components/shell/command-palette.test.tsx`, `web/lib/use-freshness.ts`, `web/lib/use-freshness.test.tsx`, `web/app/(app)/audit/page.tsx`, `web/app/api/search/route.ts`
- Modify: `web/app/(app)/layout.tsx`

**Interfaces:**
- Consumes: `listCases`, `getAudit`, `getMe`, `shortIds` (Task 5).
- Produces:
  - `GET /api/search?q=` (route handler, server-side token):
    - Returns up to 8 `{type: "case"|"vendor"|"page", label, href}` matches from `listCases` by short id, vendor or rule, plus page names.
    - It never returns tokens.
    - The handler sets `Cache-Control: no-store`.
  - `<CommandPalette>`:
    - Opened with ⌘K or Ctrl+K and the header trigger.
    - Debounced at 150 ms, with arrow keys and Enter to navigate, and Esc to close.
  - `useFreshness(intervalMs = 30000)`:
    - Calls `router.refresh()` on window `focus` and every 30 s while `document.visibilityState === "visible"`.
    - Paused while `hasPending()`; the pending override still wins.
    - Mounted once in the layout.
  - **Audit log page** (supervisor, oversight):
    - A table of seq, time, actor display name, action, target (short id when it's a case id) and outcome.
    - A "Load older" button using `before = last seq`.
    - A header badge: "Chain verified ✓" in green or "Chain verification failed ✗" in red.
    - Other roles get the 403 page.

- [ ] **Step 1: Write failing tests.**
  - `command-palette.test.tsx`:
    - ⌘K opens it.
    - Typing `cdbb` shows `AUD-CDBB69`.
    - Enter navigates to its href.
    - ⌘K pressed inside an input still opens it; it's the one global shortcut allowed.
  - `use-freshness.test.tsx` (fake timers):
    - It refreshes on focus.
    - It refreshes every 30 s while visible.
    - It doesn't refresh while hidden or while pending.
- [ ] **Step 2: Run** `npm test`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `npm test && npm run lint && npm run build`. Expected: pass.
- [ ] **Step 5: Commit** with the message `feat(web): command palette, audit log and live refresh`.

---

### Task 10: Mobile layout (added 2026-12-24 at the user's request)

**Files:**
- Create: `web/components/shell/mobile-menu.tsx`, `web/components/queue/case-cards.tsx`, `web/components/queue/case-cards.test.tsx`
- Modify: `web/components/shell/header.tsx`, `web/components/queue/case-table.tsx`, `web/app/(app)/cases/[id]/page.tsx` and `web/components/case/*` (layout classes only), `web/components/dashboard/attention-list.tsx`, `web/app/globals.css` if needed

**Interfaces:**
- Consumes: the shell (Task 5), dashboard (Task 6), queues (Task 7), case workspace (Task 8) and ⌘K (Task 9). No API changes.
- Produces: one breakpoint, Tailwind `sm` (640 px). Below it:
  - **Header:**
    - Search collapses to an icon button that opens the ⌘K palette.
    - The theme toggle and the dev user switcher move into `<MobileMenu>`, a dropdown behind a "⋯" button.
    - The header must never overflow: `document.documentElement.scrollWidth <= window.innerWidth` at 390 px.
  - **Attention list and queue tables:** they render `<CaseCards>` instead of table rows. Each card shows the full short id (`AUD-XXXXXX`), vendor, rule, amount, score and state pill, and the whole card is a link. Short ids are never truncated at any width ≥ 320 px. J/K/Enter still work on cards.
  - **Filters:** they collapse into a "Filters" button that opens a sheet.
  - **Case workspace:**
    - A single column, in this order: header, evidence, why flagged, notes, timeline.
    - The evidence table scrolls horizontally inside its own panel; the page itself does not scroll sideways.
    - The action bar is pinned to the bottom of the viewport (`sticky bottom-0`), with buttons at least 44 px tall.
  - **Charts:** they stay one per row, and the heatmap keeps its left label column.
  - At or above 640 px, nothing changes from the approved desktop design.

- [ ] **Step 1: Write failing tests.** `case-cards.test.tsx`:
  - The card shows the full `AUD-CDBB69`, `$8,043.92` and the state label.
  - The card is a single link to `/cases/{id}`.
  - J/K move the highlight between cards.
- [ ] **Step 2: Run** `cd web && npm test`. Expected: FAIL.
- [ ] **Step 3: Implement** with responsive Tailwind classes (`hidden sm:table`, `sm:hidden`) so the server renders both layouts and CSS picks one. Do not detect the device in JS for layout; `use-mobile` stays for the sidebar only.
- [ ] **Step 4: Run** `npm test && npm run lint && npm run build`. Then use the live stack at 390×844, and again at 1280×900, to check every page: Dashboard, My queue, All cases (as a supervisor), Referrals, Analytics, Vendors, Case workspace and Audit log.
  - At 390 there must be no horizontal page scroll, no truncated short ids, and the action bar must be reachable.
  - At 1280 nothing changes.
- [ ] **Step 5: Commit** with the message `feat(web): mobile layout for shell, queues and case workspace`.

Task 11's e2e suite adds a mobile project; see the step there.

---

### Task 11: End-to-end walkthrough and final verification

**Files:**
- Create: `web/playwright.config.ts`, `web/e2e/workbench.spec.ts`, `web/e2e/global-setup.ts`
- Modify: `web/package.json` (add the `"e2e": "playwright test"` script), `README.md` (an e2e line)

**Interfaces:**
- Consumes: everything above.
- Produces:
  - `global-setup.ts` builds a temp dir outside the repo (`os.tmpdir()`) and runs, with the repo `.venv` Python:
    1. `scripts.synth`
    2. `detection.run`
    3. `scripts.dev_tokens`
  - It then starts `dev_app` on port 8765, with `DEV_INPUT_DIR` set and `cwd` = the temp dir, and `next dev` on port 3765 with `APP_ENV=dev`. It waits for the API to return 401 and the web app to return 200, and tears both down afterwards.
  - Switching users in a test uses the dev switcher UI.
  - The e2e suite is **not** added to CI in this plan. It is run locally and in final verification.

- [ ] **Step 1: Write** `e2e/workbench.spec.ts`:
  - `auditor sees greeting, KPIs and only own cases`: as auditor-1, the page shows "Dana" and "Amount at risk", and My queue has 24 rows across the pages.
  - `auditor confirms a case with undo window`: open the top case → press C → the toast reads "Confirmed · Undo" → wait 6 s → reload → the state pill reads "Confirmed".
  - `undo cancels the action`: press F → click Undo → reload → still "Open".
  - `dismiss requires a reason`: press D → submit disabled → type a reason → submit → after 6 s the state is "Not an exception".
  - `evidence highlights matching fields`: on a DUP_PAY case, at least 2 amber-highlighted invoice cells.
  - `two-person rule visible`: supervisor-1 confirms case X (wait 6 s) → Approve referral is disabled with the tooltip → switch to supervisor-2 → approve → after 6 s, "Referral approved".
  - `other auditor cannot open the case`: as auditor-2, visiting auditor-1's case URL shows the not-found page.
  - `note is saved and shown in timeline`.
  - `command palette jumps to a case`.
  - `audit log shows chain verified for supervisor`.
  - Mobile project: a Playwright project with viewport 390×844 that runs `mobile: no horizontal scroll on every page` (asserting `scrollWidth <= innerWidth` on each page in Task 10's list) and `mobile: auditor confirms a case from the pinned action bar`.
- [ ] **Step 2: Run** `cd web && npx playwright install chromium && npm run e2e`. Expected: all specs pass. If one fails, fix the app code and not the test, unless the test contradicts the spec.
- [ ] **Step 3: Final verification.**
  - Run `.venv/bin/pytest -q`, `.venv/bin/ruff check .`, `.venv/bin/pip-audit`, `cd web && npm test && npm run lint && npm run build && npm audit --audit-level=high`. Expected: all clean.
  - Take screenshots of the dashboard and the case workspace at 1280 px, in both themes, into the OS temp dir, and compare them with the approved mockup.
- [ ] **Step 4: Commit** `web/playwright.config.ts web/e2e web/package.json web/package-lock.json README.md` with the message `test(web): end-to-end workbench walkthrough`.
