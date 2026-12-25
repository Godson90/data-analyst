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

## Final run (run 2)

| Endpoint | Requests | Failures | p50 ms | p95 ms | p99 ms | max ms |
|---|---:|---:|---:|---:|---:|---:|
| GET /cases | 23,453 | 0 | 17 | 92 | 200 | 753 |
| GET /cases/{id} | 14,234 | 0 | 8 | 59 | 180 | 686 |
| GET /cases/{id}/evidence | 8,749 | 0 | 8 | 61 | 200 | 671 |
| GET /stats | 34,409 | 0 | 17 | 85 | 220 | 767 |
| GET /audit?kind=changes | 885 | 0 | 15 | 86 | 210 | 639 |
| GET /users (setup, supervisors) | 39 | 0 | 19 | 169 | 169 | 169 |
| POST /cases/{id}/notes | 4,124 | 0 | 12 | 79 | 210 | 446 |
| POST /cases/{id}/disposition | 2,534 | 0 | 11 | 74 | 200 | 659 |
| POST /cases/{id}/assignment | 245 | 0 | 13 | 91 | 180 | 345 |
| **Aggregated** | **88,672** | **0** | 14 | 81 | 210 | 767 |

- Errors: 0 failures, 0 responses with status 5xx, 0 connection errors.
- Expected contention treated as success: 2,317 dispositions answered 409; 157 requests by
  auditors whose case had been reassigned meanwhile answered 403/404 (they drop the case).
  All are audited like any other request.
- Audit integrity (`python -m loadtest.check`, exit 0):
  `audit check PASS: verify=ok rows=88673 seq=1..88673 gap_free=True expected_audited_requests=88673 match=True`
  (88,672 audited requests plus 1 baseline row from the readiness probe; seeding writes none.)

| Threshold | Target | Result | |
|---|---|---|---|
| p95 reads | < 500 ms | 59-92 ms (worst: `/cases` 92) | pass |
| p95 writes | < 1 s | 74-91 ms | pass |
| 5xx | 0 | 0 | pass |
| check.py | exit 0 | exit 0 | pass |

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

## Post-fix check (review round 1)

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
