CREATE TABLE jobs (
    id bigserial PRIMARY KEY,
    kind text NOT NULL,
    case_id text,
    payload jsonb NOT NULL DEFAULT '{}',
    status text NOT NULL CHECK (status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')),
    attempts int NOT NULL DEFAULT 0,
    max_attempts int NOT NULL DEFAULT 3,
    run_after timestamptz NOT NULL DEFAULT now(),
    lease_until timestamptz,
    last_error text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX jobs_one_active_per_case
    ON jobs (kind, case_id)
    WHERE status IN ('queued', 'running') AND case_id IS NOT NULL;

CREATE INDEX jobs_status_run_after ON jobs (status, run_after);
