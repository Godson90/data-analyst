CREATE TABLE agent_runs (
    run_id uuid PRIMARY KEY,
    case_id text NOT NULL REFERENCES cases (case_id),
    job_id bigint REFERENCES jobs (id),
    requested_by text NOT NULL,
    current_step text,
    error text,
    tokens_used bigint NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX agent_runs_case_created ON agent_runs (case_id, created_at DESC);

CREATE TABLE agent_steps (
    id bigserial PRIMARY KEY,
    run_id uuid NOT NULL REFERENCES agent_runs (run_id),
    seq int NOT NULL,
    agent text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('model', 'tool')),
    model text,
    tool text,
    request jsonb NOT NULL,
    response jsonb,
    input_tokens int,
    output_tokens int,
    tokens int,
    request_sha256 text,
    outcome text,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (run_id, seq)
);

CREATE TABLE token_usage_daily (
    day date PRIMARY KEY,
    tokens bigint NOT NULL
);

CREATE TABLE dossiers (
    run_id uuid PRIMARY KEY REFERENCES agent_runs (run_id),
    case_id text NOT NULL,
    body jsonb NOT NULL,
    workpaper_md text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
