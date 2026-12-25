# Auditor Workbench UI: follow-ups

These items were deferred during the build of `feat/workbench-ui` (plan: `2026-12-24-auditor-workbench-ui.md`). The final whole-branch review triaged every one as **OK to follow up**: none is a security, access or money-correctness issue.

## Before real (non-demo) use
- **Audit log volume.** The 30 s freshness refresh and ⌘K writes read records (`read_me`, `list_cases`, …) on every request, which buries dispositions on `/audit`. `GET /audit` also re-verifies the whole chain on every call.
  - Add an action filter, defaulting to "changes only".
  - Cache `verify()` keyed on `head()`.
- **Heatmap ranking.** The heatmap shows the first 8 agencies alphabetically; rank them by exposure.
- **Times are server-local.** Audit timestamps use the server's locale and time zone, and so does the greeting. Render them in the viewer's zone, or label the zone.
- **Upgrade `pip` in the venv.** `pip-audit` reports 12 known issues in pip 25.1.1 itself (fixed in ≥25.3). Project dependencies are clean.
- **`out/dev/tokens.json` permissions.** Write the file with mode 0600.

## UX polish
- Queue "Case" column and cards: show `vendor_name`, not the vendor id.
- Mobile cards: add a sort control.
- On mobile, the toast can overlap the pinned action bar.
- Breadcrumb: always reads "My queue", even when the case was opened from All cases.
- Case header short id: ignores collisions with other ids in the same view.
- Queue: a malformed `minAmount` filter is silently treated as 0.
- Queue: J/K are case-sensitive.
- Queue accessibility:
  - `aria-selected` sits on a plain `tr`;
  - rows aren't focusable;
  - empty `<ul>` when there are zero rows.
- Constant "Toggle theme" label: add `aria-pressed` to restore which theme comes next.
- Pending store: after an earlier action on a case fails, later queued actions on that case are still sent. The API enforces each one, so this is noisy, not unsafe.
- Dev only: switching user in the DEV switcher during the undo window sends the pending action as the new user.

## Code health
- Keep one role→page map for the sidebar, the search route and the page guards; today the search route duplicates the list.
- `canWorkCase` lives in `lib/pending.ts`; move it to `lib/permissions.ts`.
- `notes-panel.tsx`: `timeAgo` in a client component can produce a hydration mismatch at minute boundaries.
- Untested:
  - `requireShown` in `use-list-keys`;
  - `applyPending`'s `confirmed_by`;
  - palette debounce, Esc and ArrowDown;
  - `error.tsx`.
- `case-cards.test.tsx` patches `getClientRects` on the prototype without restoring it.
- e2e global setup:
  - the temp dir leaks if a Python step throws;
  - the `6_000` literal duplicates `UNDO_WINDOW_MS`;
  - the "Needs follow up" and "Flagged" pills aren't sampled for contrast.
- Small API items:
  - evidence ids aren't de-duplicated;
  - no tests for `_path_target` on 401/422;
  - the manifest is read twice in `dev_app`;
  - notes per case are unbounded.
