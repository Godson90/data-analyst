# Load test (300 users)

Locust scenario against the case API on Postgres, plus an audit-integrity check.
Install: `pip install -e '.[loadtest]'`. Needs `docker compose up -d db`.

```bash
export PYTHONPATH=. APP_ENV=dev
LOAD_URL=postgresql://audit:audit@127.0.0.1:5433/audit_load
mkdir -p out/loadtest && cd out/loadtest   # all outputs stay under the git-ignored out/
export PYTHONPATH=../..
PY=../../.venv/bin

$PY/python -m scripts.synth --out out/synth --payments 20000
$PY/python -m detection.run --input out/synth --out out/runs
$PY/python -m scripts.dev_tokens --out out/dev --users 300
$PY/python -m db.reset --url $LOAD_URL            # fresh database (dev only)

DATABASE_URL=$LOAD_URL DEV_INPUT_DIR=out/synth DEV_JWT_PUBLIC_KEY="$(cat out/dev/dev_public.txt)" \
  DEV_USERS="$(cat out/dev/users.json)" \
  $PY/uvicorn api.main:dev_app --factory --host 127.0.0.1 --port 8000 --workers 4 &

LOADTEST_DEV_DIR=out/dev LOADTEST_REQUESTS_FILE=out/requests.json \
  $PY/locust -f ../../loadtest/locustfile.py --headless -u 300 -r 30 -t 10m --stop-timeout 30 \
  --host http://127.0.0.1:8000 --csv out/run

# --baseline = audit rows written before the test (the readiness probe's 401; seeding writes none)
$PY/python -m loadtest.check --url $LOAD_URL --requests-file out/requests.json --baseline 1
```

(`--workers 4` uvicorn needs the app started from the directory holding `out/runs`.)

Mix: reads 80 (`/cases` 25, `/cases/{id}` 25, `/cases/{id}/evidence` 15, `/stats` 10,
`/audit?kind=changes` 5, supervisors/oversight only), writes 15 (notes 8, dispositions 5,
reassignments 2, supervisors only), think time 1-3 s. Each locust user is one dev identity;
case ids come from the user's own `/cases` response. A disposition first reads
`/cases/{id}`, skips cases already final, and picks a valid next state (open ->
confirmed/not_an_exception/needs_follow_up, needs_follow_up -> confirmed/not_an_exception), so a 409 is a true race
with another user (counted as success, as `expected_409`; successes as `dispositions_ok`); an auditor whose case was reassigned meanwhile gets
403/404, drops it from its list and counts it as `stale_case_access` (success). Everything
else non-2xx is a failure. The run is failed (exit code 1) if `stale_case_access` exceeds
the number of reassignments performed, since each reassignment strands at most one auditor. Roles that cannot perform a task (e.g. oversight writing) read
`/stats` instead. Dossier requests and referrals (supervisor two-person approval) are deferred to Plan B.
`AUDIT_FULL_VERIFY_SECONDS` (default 300) sets how often each API worker runs its forced full
verify; the recorded run used 60 so it fires several times.

`--stop-timeout 30` lets in-flight requests finish and be recorded, so the audited-request
count is exact. Case count is about 150, so most of the 240 auditors own no case and read
`/stats` instead of case endpoints.

Pass: p95 < 500 ms reads, < 1 s writes, zero 5xx, `loadtest.check` exits 0 (verify passes,
`seq` gap-free from 1, audit rows == audited requests).
