-- Supervisory review (T6, T7): QA / supervisor review notes, per-user independence
-- statements and the two-supervisor referral sign-off.
CREATE TABLE review_notes (
    id          bigserial PRIMARY KEY,
    case_id     text NOT NULL,
    run_id      uuid NULL REFERENCES agent_runs (run_id),
    author      text NOT NULL,
    body        text NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    resolution  text NULL,
    resolved_by text NULL,
    resolved_at timestamptz NULL,
    CHECK ((resolution IS NULL) = (resolved_by IS NULL)
           AND (resolution IS NULL) = (resolved_at IS NULL)),
    CHECK (resolved_by IS NULL OR resolved_by <> author)
);
CREATE INDEX review_notes_case_idx ON review_notes (case_id, id);

CREATE TABLE independence_statements (
    case_id         text NOT NULL,
    user_id         text NOT NULL,
    statement       text NOT NULL,
    parties_checked jsonb NOT NULL CHECK (jsonb_typeof(parties_checked) = 'array'),
    created_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (case_id, user_id)
);

CREATE TABLE referral_approvals (
    case_id    text NOT NULL,
    approver   text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (case_id, approver)
);

-- 0012's default privileges grant app_runtime full DML on new tables. Independence statements
-- and referral approvals are append-only; a review note may only gain its resolution.
-- mcp_reader gets nothing on any of these tables.
REVOKE UPDATE, DELETE ON independence_statements, referral_approvals FROM app_runtime;
REVOKE UPDATE, DELETE ON review_notes FROM app_runtime;
GRANT UPDATE (resolution, resolved_by, resolved_at) ON review_notes TO app_runtime;
