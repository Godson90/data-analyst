CREATE TABLE cases (
    case_id text PRIMARY KEY,
    finding jsonb NOT NULL,
    state text NOT NULL,
    confirmed_by text,
    referred_by text
);

CREATE TABLE case_assignees (
    case_id text NOT NULL REFERENCES cases (case_id) ON DELETE CASCADE,
    user_id text NOT NULL,
    PRIMARY KEY (case_id, user_id)
);

CREATE TABLE case_history (
    id bigserial PRIMARY KEY,
    case_id text NOT NULL REFERENCES cases (case_id) ON DELETE CASCADE,
    entry jsonb NOT NULL
);

CREATE TABLE case_notes (
    id bigserial PRIMARY KEY,
    case_id text NOT NULL REFERENCES cases (case_id) ON DELETE CASCADE,
    author text NOT NULL,
    created_at timestamptz NOT NULL,
    text text NOT NULL
);

CREATE TABLE audit_log (
    seq bigint PRIMARY KEY,
    ts text NOT NULL,
    actor text NOT NULL,
    action text NOT NULL,
    target text NOT NULL,
    detail jsonb NOT NULL,
    prev_hash text NOT NULL,
    hash text NOT NULL,
    kind text NOT NULL
);

CREATE TABLE audit_head (
    id int PRIMARY KEY CHECK (id = 1),
    seq bigint NOT NULL,
    hash text NOT NULL
);

INSERT INTO audit_head (id, seq, hash) VALUES (1, 0, repeat('0', 64));
