# Auditor Workbench UI: Design

**Status:** draft, awaiting approval · **Date:** 2026-12-24
**Builds on:** Phase 0/1 (`docs/architecture.md`, PR #2). **Mockups:** `.superpowers/brainstorm/54480-1798144379/content/combined-v2.html` (approved).

## Intent

The Phase 1 web app is a plain, read-only table and detail page. Auditors need a **full case-working tool with dashboards and analytics**, one they can run their whole caseload from:
- see what needs attention;
- verify a flag against the underlying payments;
- record their work;
- act on cases: confirm, dismiss, follow up, refer.

Supervisors also need oversight. The tool should look and feel like a modern, interactive SaaS product.

**Success:** an auditor can go from "Good morning" to a dispositioned case without leaving the app or reading raw ids. Every action is visible in the UI and recorded in the audit log.

## Goals
- A modern, dynamic UI in the approved visual direction (below).
- Auditors can act on cases in the UI, not only through the API.
- Flags can be verified against the actual payment records behind them.
- Analytics on exposure by rule, vendor, agency and state.
- Role differences (auditor, supervisor, oversight) are visible and enforced.

## Non-goals (this project)
- Real sign-in (Entra/MSAL), a persistent database, document attachments, workpaper drafting, LLM agents. These are Phase 2.
- New detection rules, or changes to rule logic.
- ~~Mobile layouts.~~ **Changed 2026-12-24 by the user:** a mobile layout is in scope, as plan Task 10. The app is still desktop-first and must not break at 1280 px wide; below 640 px it adapts, with no horizontal scroll at 390 px.

## Anti-goals (failure even if it "works")
- **The browser ever holds a bearer token.** Tokens stay server-side (Next.js server actions or route handlers only).
- **Any action that skips the API's checks or the audit log.** The UI never decides permissions on its own; it only mirrors what the API enforces.
- **Accusatory wording anywhere in system-generated UI text.** Flags are "potential exceptions" that "require verification"; the neutral banner stays on case pages.
- **Money shown or computed as a float.** Amounts arrive as decimal strings and are formatted, never added up in JS floats; totals come from the server.
- Charts that look impressive but mislead, for example sparklines drawn from fake history.

## Approaches considered
- **A. Front end only, on today's API.** Fastest. Rejected: auditors can't see the payments behind a flag, so they can't verify one.
- **B. Front end plus small API additions.** **Chosen by the user.** Adds evidence, notes, reassignment, stats and an audit-log read. Each addition is role-checked and audited.
- **C. Full case management now** (database, Entra, attachments). Rejected for now: it is Phase 2 itself and deserves its own planning.

## Visual direction (decided by the user)
- **Shell and density from B:** dark by default, thin borders, tight rows, keyboard-first, Linear-like. A light-mode toggle is included.
- **Greeting and titling from A:** "Good morning, {name}", plus a one-line summary of what needs attention, and plain-English page and case titles.
- **Charts from C:** KPI cards with trend lines, a cases-by-state donut, top vendors by exposure, an agency × rule heatmap.
- One indigo accent. Amber highlights mark matching evidence fields.

## Pages

| Page | Who | Content |
|---|---|---|
| Dashboard | all | Greeting and summary line. KPI cards: amount at risk, open cases, confirm rate, referrals. Donut by state. Top vendors by exposure. Agency × rule heatmap. "Needs your attention" list. Supervisors also get a team-workload card. Scope is the caller's visible cases. |
| My queue | auditor, supervisor | Table of the caller's assigned cases. Search; filters for rule, state, score, amount and vendor; sortable columns; saved views. J/K to move, Enter to open. |
| All cases | supervisor, oversight | Same table across all cases, with an assignee column and filter. |
| Case workspace | per access | Title in plain English, for example "Potential duplicate payment · Vendor V00156". State pill, rule and version, score, amount at risk, assignee. Action buttons with shortcuts: Confirm (C), Not an exception (D, reason dialog required), Follow-up (F). Supervisors also get Approve referral and Reassign. Evidence table, "Why this was flagged", Notes, Timeline. |
| Referrals | supervisor, oversight | Confirmed cases awaiting referral approval, and approved referrals. |
| Analytics | all (scoped) | The dashboard charts at larger size, with filters (rule, agency, vendor) and exposure over time by payment month. |
| Vendors | all (scoped) | Vendor list ranked by exposure. Vendor page: name, all flags, total exposure. |
| Audit log | supervisor, oversight | Read-only, paginated list of audit records (who, action, target, outcome, time), with a "chain verified ✓ / ✗" indicator. |

**Two-person rule in the UI:** Approve referral is disabled, with the tooltip "You confirmed this case; another supervisor must approve the referral", when the caller is `confirmed_by`. The API stays the authority: a 409 still shows a clear message.

**Short case ids:** shown as `AUD-` plus the first 6 hex characters of `case_id`, uppercased (e.g. `AUD-CDBB69`). They are stable across runs because they derive from the finding id, and ⌘K searches them. The full id is shown in the case workspace (copyable). The display id must be unique among loaded cases; if two collide, extend both to 8 characters.

## Behaviour
- **Actions:**
  - Optimistic update and a toast with **Undo for 5 seconds**. The server action is sent only after the undo window closes.
  - If the API rejects the action (403/409/422), the UI rolls back and the toast shows the API's message.
  - The dismiss dialog cannot be submitted with a blank reason.
- **Freshness:** pages revalidate on window focus and every 30 s while visible, so another user's actions appear without a manual reload.
- **⌘K command palette:** jump to a case (short id, vendor, rule) or a page.
- **States:** loading skeletons, empty states ("No cases match these filters"), and an error state per panel. One failing panel must not blank the page; this fixes the Phase 1 `formatMoney` deferred minor.
- **Accessibility:** keyboard reachable, visible focus, and contrast at least WCAG AA in both themes. Shortcuts never fire while typing in an input.

## Backend additions (FastAPI, `api/`)
All new endpoints use the existing `Caller` auth, role checks and `respond`/audit pattern, return 404 for invisible cases (never 403-vs-404 leaks), and use the bounded `audit_target`.

| Endpoint | Roles | Returns / does |
|---|---|---|
| `GET /cases/{id}/evidence` | readers of the case | For each evidence id that is a payment: `payment_id, pay_date, invoice_no, invoice_date, amount (string), agency, po_id, cardholder_id`. For `vendor:`/`employee:`/`exclusion:` evidence: a typed summary (id and matched field names, no bank or address values). Also returns `matching_fields`, the fields that the flagged payments share. Audited as `read_evidence`. |
| `GET /cases/{id}/notes`, `POST /cases/{id}/notes` | read: readers; write: assignee or supervisor | Notes are `{author, created_at, text}`. Text is 1–2000 chars and stripped. It is not language-guarded (human text, per the T8 ruling). POST is audited with the note text in the detail, using the same hook-inside-lock pattern as dispositions. |
| `POST /cases/{id}/assignment` | supervisor | Body `{assignee}`. The assignee must be in the configured auditor list. Replaces the assignees. Audited with from and to. |
| `GET /stats` | all readers | Server-computed over the caller's visible cases: totals (amount at risk as a string, counts by state, confirm rate), by rule, top 10 vendors, agency × rule matrix, and monthly exposure by payment month. Amounts are decimal strings. |
| `GET /audit?limit&before` | supervisor, oversight | Paginated audit records, newest first, plus `{verified: bool}` from `AuditLog.verify()`. Itself audited as `read_audit`. |
| `GET /me` | any authenticated user | `{user_id, roles, display_name}`, used for the greeting and role-aware UI. |

**Evidence source:** the API loads the run's input payments, vendors and employees read-only. `dev_app` takes `DEV_INPUT_DIR` and **refuses to start unless each file's sha256 matches the run manifest's `input_sha256`**. That way the evidence shown is exactly the data the rule saw.

**Agency for stats:** taken from the finding's evidence payments. Findings with no payment evidence count under "—".

**Auditor list and display names:** in dev, from `DEV_USERS`, a JSON map `user_id → {display_name, roles}`. Production identity is Phase 2 (Entra).

## Front end (`web/`)
- **Stack:** stay on Next.js 16 + Tailwind + shadcn/ui.
  - Add shadcn `chart` (Recharts), `command` (cmdk), `sonner` toasts, `dialog`, `tooltip`, `dropdown-menu`, `tabs`, `skeleton`, `input`, `select` and `sidebar`.
  - Add `next-themes` for the theme toggle.
  - Pin all versions and keep `npm audit` clean.
- **Data:** Server Components fetch through `lib/` as today. Mutations go through **server actions** that attach the server-only token. No client-side fetch to the API.
- **Dev user switcher:** visible only when `APP_ENV=dev`. It stores the chosen dev user in an httpOnly cookie; the server maps it to a token from `DEV_TOKENS` (a server-only env JSON). It is not rendered, and the cookie is ignored, outside dev.

## Testing
- **API:** pytest for every new endpoint:
  - role allowed/denied;
  - invisible case → 404;
  - audit record written;
  - evidence matching fields;
  - input-hash mismatch refuses start;
  - notes length bounds;
  - assignment to an unknown user → 422;
  - stats amounts are strings and sum exactly.
- **Web:** Vitest for pure helpers (short id and collisions, money formatting, matching-field highlight, undo timer). Component tests for the action bar (two-person disable, reason required).
- **End to end:** Playwright, run against `dev_app` and synthetic data:
  - auditor confirms;
  - supervisor approves the referral;
  - the self-approval button is disabled;
  - another auditor's case returns 404.

## Clarifications (from the builder check; ★ = designer's call, open to correction)

1. **Input integrity check.**
   - `dev_app` reads `DEV_INPUT_DIR` with the same `load_inputs()` used by `detection.run`.
   - It recomputes `_hash_frame` per input and refuses to start unless **every** key in the manifest's `input_sha256` matches (payments, vendors, employees, exclusions).
   - `run.py` and the manifest format do not change. ★
2. **State on restart.** In-memory state is lost on restart in dev; persistence is a Phase 2 non-goal. The audit log persists.
   - The **Timeline** is built from `case.history`, which exists today.
   - A new `case.notes` list is added. Notes use the same deep-copy and hook-inside-lock pattern as dispositions.
   - No audit-log replay at startup.
3. **Trend lines.** Only **Amount at risk** gets a trend line, from monthly exposure by payment month. The other KPI cards show a value with no trend. The "▲3 this week" delta from the mockup is dropped, because there is no history to compute it from honestly. ★
4. **Roles.** Use the existing sets in `api/main.py`:
   - read: auditor, supervisor, oversight;
   - read all: supervisor, oversight;
   - disposition: auditor (assigned) or supervisor.

   Further rules:
   - **data_steward and admin get no case access** (least privilege).
   - Reassign is **supervisor only**.
   - Notes can be written by the assignee or a supervisor.
   - Oversight is read-only everywhere, including the audit log.
   - The UI hides controls the caller can't use; the API still enforces everything.
5. **Metric definitions.** ★
   - **Amount at risk:** the sum over cases in `open` or `needs_follow_up`.
   - **Confirm rate:** (confirmed + referral_approved) ÷ (all dispositioned: confirmed + referral_approved + not_an_exception). It shows "—" when the divisor is 0.
   - **Referrals:** the count of `referral_approved`; "awaiting" is the count of `confirmed`.
   - **Needs your attention:** `open` and `needs_follow_up` cases, ordered by score descending, then amount.
   - **Overlap:** findings from different rules can cite the same payment. Vendor and agency exposure therefore sum per finding, and the chart subtitle says "flagged exposure; findings may overlap across rules". This keeps the chart honest without inventing a deduplication rule.
   - **Agency:** a finding counts under its **primary agency**, the agency with the most evidence payments (ties broken alphabetically). Findings with no payment evidence count under "—".
6. **Dev identity.**
   - A new `scripts/dev_tokens.py` generates an RSA keypair and 8-hour tokens for each user in `DEV_USERS`. Output goes to a git-ignored `out/dev/` directory.
   - The tokens include `oid` and `scp`, and use roles from `DEV_USERS`.
   - The API reads `display_name` for `/me` from `DEV_USERS`, not from the token.
   - The web server reads `APP_ENV` and `DEV_TOKENS` from its own environment.
   - In production, `/me` falls back to `user_id` as the display name. ★
7. **Undo versus freshness.**
   - Pending (undo-window) actions override revalidated data for their case until they are sent or undone.
   - Navigating within the app sends pending actions immediately.
   - Closing the tab with a pending action triggers the browser's "leave page?" prompt. Actions are never silently dropped. ★
8. **Non-payment evidence.** ★
   - **VEND_EMP:** shows vendor id and name, employee id, and `matching_fields`, the names of the matched fields (address, bank_account, phone). It never shows the values or the employee's name.
   - **EXCL_MATCH:** shows the exclusion source, the matched-on basis (TIN or name, from the finding), and the listed name.
   - **DUP_PAY / SPLIT_PO:** `matching_fields` lists the payment fields that are identical across all evidence payments (e.g. invoice_no, amount, po_id, cardholder_id).

## Left to the builder
Exact spacing and typography, chart colours within the approved palette, component file structure, skeleton designs, how saved views are stored (local storage is fine for now), and the empty-state copy (neutral wording).
