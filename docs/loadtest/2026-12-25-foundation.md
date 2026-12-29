# Load test: 300 concurrent users (Phase 2 foundation)

Date 2026-12-25. Scenario, commands and pass criteria: `loadtest/README.md`.

## Setup

- Machine: Apple M4, 10 cores, 16 GB RAM, macOS; Postgres 17 in Docker Desktop. The Locust
  load generator, the API (uvicorn, 4 worker processes) and the database all ran on this one
  machine, so the numbers are conservative for the API and optimistic for the network.
- Data: `synth --payments 20000` (20,150 payment rows), detection run, **149 cases**; fresh
  `audit_load` database; 300 dev users (240 auditors, 39 supervisors, 21 oversight).
- Locust 2.48.0: `-u 300 -r 30 -t 10m --stop-timeout 30`, think time 1-3 s.
- Mix over the run (88,672 requests, ~148 req/s): `/cases` 26%, `/stats` 39% (includes
  fallbacks for roles/users with nothing to act on, mostly auditors without a case),
  `/cases/{id}` 16%, `/cases/{id}/evidence` 10%, notes 5%, dispositions 3%,
  `/audit?kind=changes` 1%, reassignments 0.3%. Dossier requests are deferred to Plan B.

## Final run (run 3, at the fix head)

Code: branch `feat/phase-2-foundation` after the final-review fixes (sticky bad verify,
constant-size verify cache, periodic forced verify and pool close inside `create_app`'s
lifespan, `audit_log (kind, seq DESC)` index, state-aware disposition mix). Exactly the
procedure in `loadtest/README.md` (fresh `audit_load`, `synth --payments 20000`, 149 cases,
`dev_tokens --users 300`, `uvicorn --workers 4`, `locust -u 300 -r 30 -t 10m --stop-timeout 30`),
with one deliberate change: **`AUDIT_FULL_VERIFY_SECONDS=60`** (default 300), so each of the 4
workers ran its forced full-chain scan about 10 times during the run, over a chain growing to
~89k rows. Run 3 is therefore a worse case than production defaults.

| Endpoint | Requests | Failures | p50 ms | p95 ms | p99 ms | max ms |
|---|---:|---:|---:|---:|---:|---:|
| GET /cases | 23,288 | 0 | 20 | 160 | 490 | 2,316 |
| GET /cases/{id} | 14,821 | 0 | 10 | 120 | 410 | 1,887 |
| GET /cases/{id}/evidence | 8,418 | 0 | 9 | 130 | 450 | 1,612 |
| GET /stats | 36,924 | 0 | 21 | 160 | 470 | 2,046 |
| GET /audit?kind=changes | 915 | 0 | 18 | 170 | 540 | 2,097 |
| GET /users (setup, supervisors) | 39 | 0 | 25 | 92 | 100 | 105 |
| POST /cases/{id}/notes | 4,039 | 0 | 14 | 150 | 430 | 2,036 |
| POST /cases/{id}/disposition | 187 | 0 | 9 | 24 | 50 | 101 |
| POST /cases/{id}/assignment | 232 | 0 | 16 | 250 | 740 | 840 |
| **Aggregated** | **88,863** | **0** | 18 | 150 | 460 | 2,316 |

- Errors: 0 failures, 0 responses with status 5xx, 0 connection errors; no
  "verification FAILED" or traceback in the server log.
- Dispositions: 187 succeeded (200), **0 answered 409**, 0 other. The scenario now reads
  `/cases/{id}` first and picks a valid next state (open to confirmed / not_an_exception /
  needs_follow_up; needs_follow_up to confirmed / not_an_exception), so 409 can only be a real
  race. The ceiling is supply, not the mix: 149 cases take at most two successful
  dispositions each, and once a user's cases are final they read `/stats` instead. Dispositions
  therefore exercise the case-lock + `audit_head` write path 187 times, against about 220 in run 2
  but with no 409s diluting the latency figure (p95 24 ms).
- Reassignments 232; 130 requests by auditors whose case had moved answered 403/404 (<= 232, as required).
- Referrals: not in the mix. Supervisor two-person referral load moves to Plan B, where it is
  re-run together with the dossier mix (Ruling 4); referral latency at load is unproven.
- Audit integrity (`python -m loadtest.check`, exit 0):
  `audit check PASS: verify=ok rows=88864 seq=1..88864 gap_free=True expected_audited_requests=88864 match=True`
  (88,863 audited requests plus 1 baseline row from the readiness probe).

| Threshold | Target | Result | |
|---|---|---|---|
| p95 reads | < 500 ms | 92-170 ms (worst: `/audit` 170) | pass |
| p95 writes | < 1 s | 24-250 ms | pass |
| 5xx | 0 | 0 | pass |
| check.py | exit 0 | exit 0 | pass |

Cost of in-process full scans: versus run 2 (below) read p95 rose from 59-92 ms to 120-170 ms
and p99 to 410-540 ms, max to about 2 s, because every 60 s each worker holds the GIL for a
full rescan of a growing chain. That is within the targets here, but it grows with the chain;
moving full verification out of the API workers into one advisory-locked job is the first Plan B
item (final review I1 follow-up).

## Previous run (run 2, before the review fixes)

At 74d5d99, before the periodic forced scan and with the old 91%-409 disposition mix
(88,672 requests, 0 failures, 0 5xx; 2,534 dispositions of which 2,317 were 409). Read p95
59-92 ms, write p95 74-91 ms, check PASS (`rows=88673`). Superseded by run 3.

## Earlier run (run 1): thresholds missed

Same setup and code before the fix below, without `--stop-timeout` (83,538 requests, 0
failures, 0 5xx):

| Endpoint | p50 ms | p95 ms | p99 ms |
|---|---:|---:|---:|
| GET /audit?kind=changes | 720 | 12,000 | 23,000 |
| GET /stats | 27 | 720 | 1,400 |
| GET /cases | 26 | 650 | 1,300 |
| GET /cases/{id} | 14 | 610 | 1,200 |
| GET /cases/{id}/evidence | 14 | 600 | 1,200 |
| POST /cases/{id}/disposition | 20 | 730 | 1,700 |
| POST /cases/{id}/notes | 22 | 630 | 1,300 |

Reads missed the 500 ms p95 target; writes passed (< 1 s) but were close.

Top offender: `GET /audit`. Each call ran `AuditLog.verify()`, which rescanned the entire hash
chain (up to ~85k rows, hashing each in Python) whenever the head had moved, i.e. almost
always under write load. The scan is CPU-bound Python inside the API worker, so it stalled
every other request on that worker (12 s p95 on `/audit` itself, ~600-700 ms p95 elsewhere).

Fix (`api/audit.py`, hardened after review, see Post-fix check): when the head moves, `verify()` now checks only the rows appended since
its last successful scan (chaining from the last verified hash); `force=True` still rescans
everything, and the anchor/head checks are unchanged. Tests:
`test_verify_after_head_moves_scans_only_new_rows` (scans start after the verified prefix and
tampering in a new row is still caught) and the existing cache and forced-scan tests.

Run 1's check also failed: 101 audit rows more than counted requests. These were requests in
flight when Locust stopped (the server had audited them, the client never recorded a
response). Run 2 uses `--stop-timeout 30` so every request completes before the total is
written; the count then matched exactly.

## Post-fix check (review round 1, superseded by run 3)

After review, incremental verify gained a bounded-staleness guarantee: a daemon thread runs
`verify(force=True)` every `AUDIT_FULL_VERIFY_SECONDS` (default 300) without holding the cache
lock, and a bad incremental result falls back to a full scan. The locustfile also fails the run
if `stale_case_access` exceeds the reassignments performed. The 10-minute run was not repeated;
a smoke run (`-u 50 -t 60s`, 4 workers) gave 1,545 requests, 0 failures, 0 5xx, p95 under
30 ms, and `loadtest.check` PASS (`rows=1546 seq=1..1546 gap_free=True match=True`, 1 baseline
row).

## Notes

- A first-ever `/audit` call in each worker still scans the whole chain once; at 85k rows
  that is a one-time cost per worker process and `GET /audit` max latency was 639 ms.
- Only 149 cases for 240 auditors: most auditors have no case, which lowers case-endpoint
  traffic and raises `/stats` share. Supervisors and oversight list all cases per
  `/cases` call.

## Phase 3A A8 re-run (audit_head lock taken last, 5 s lock / 15 s statement timeouts)

Date 2026-12-28, code at 9232294 (`CaseStore._mutate` applies the change, then writes the
audit record, so the global `audit_head` row lock is held only for the audit insert and commit).
Same machine, data (`synth --payments 20000`, 149 cases, fresh `audit_load`, 300 dev users),
`uvicorn --workers 4`, and Locust `-u 300 -r 30 -t 10m --stop-timeout 30` as the Final run.
Deviations from the Final run, stated so the comparison is read correctly:

- **Scenario file:** the current `loadtest/locustfile.py` is the Plan B mix (dossier runs and
  referrals, which need the agent worker, MCP servers and keys; the worker was not started).
  The re-run used the scenario as it stood at c9d0c0f (the Final run's file, no dossier or
  referral traffic), kept outside the repo, so the mix matches the Phase 2 figures. A first
  attempt with the current file was discarded: every referral call returned 422 (the scenario
  posts no `reason`, which A6 made mandatory; a harness bug, not an API regression) and the
  laptop slept mid-run (the 10-minute run took 23 minutes), so its latencies mean nothing.
  The re-run was held awake with `caffeinate`.
- **`AUDIT_FULL_VERIFY_SECONDS=300`** (the default) instead of 60, so the periodic full scan
  fired fewer times than in the Final run (about 2 per worker instead of about 10). Some of the
  improvement over the Final run is therefore not due to A8. A like-for-like effect of A8 alone
  would need the Final run's 60 s setting; that was not measured.
- `loadtest.check --baseline 0`: no readiness probe was sent, so there is no baseline row.

| Endpoint | Requests | Failures | p50 ms | p95 ms | p99 ms | max ms |
|---|---:|---:|---:|---:|---:|---:|
| GET /cases | 23,790 | 0 | 8 | 15 | 63 | 483 |
| GET /cases/{id} | 15,242 | 0 | 6 | 13 | 19 | 349 |
| GET /cases/{id}/evidence | 8,590 | 0 | 6 | 13 | 18 | 282 |
| GET /stats | 37,434 | 0 | 8 | 15 | 21 | 493 |
| GET /audit?kind=changes | 939 | 0 | 14 | 30 | 43 | 70 |
| GET /users (setup) | 39 | 0 | 20 | 93 | 100 | 100 |
| POST /cases/{id}/notes | 4,020 | 0 | 10 | 19 | 27 | 248 |
| POST /cases/{id}/disposition | 201 | 0 | 10 | 17 | 25 | 55 |
| POST /cases/{id}/assignment | 238 | 0 | 11 | 21 | 25 | 28 |
| **Aggregated** | **90,493** | **0** | 8 | **15** | 26 | 493 |

- Aggregated p95 15 ms against the Phase 2 Final run's 150 ms; write p95 17-21 ms against
  24-250 ms. At or below the Phase 2 figure on every row. 0 failures, 0 5xx, no traceback or
  "verification FAILED" in the server log.
- Audit integrity (`python -m loadtest.check`, exit 0):
  `audit check PASS: verify=ok rows=90493 seq=1..90493 gap_free=True expected_audited_requests=90493 match=True`.
