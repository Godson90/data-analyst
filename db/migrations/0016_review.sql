-- Human review of the AI dossier (T4, T5): per-claim verifications and versioned auditor
-- workpaper edits. Both are append-only: a later entry supersedes, nothing is changed or removed.
CREATE TABLE claim_verifications (
    id         bigserial PRIMARY KEY,
    run_id     uuid NOT NULL REFERENCES agent_runs (run_id),
    case_id    text NOT NULL,
    claim_id   text NOT NULL,
    verifier   text NOT NULL,
    verdict    text NOT NULL CHECK (verdict IN ('agree', 'disagree', 'could_not_trace')),
    note       text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX claim_verifications_run_idx ON claim_verifications (run_id, claim_id, created_at DESC);

CREATE TABLE workpaper_versions (
    id         bigserial PRIMARY KEY,
    run_id     uuid NOT NULL REFERENCES agent_runs (run_id),
    case_id    text NOT NULL,
    author     text NOT NULL,
    body_md    text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX workpaper_versions_run_idx ON workpaper_versions (run_id, id DESC);

-- 0012's default privileges grant app_runtime full DML on new tables; take back UPDATE/DELETE.
-- mcp_reader gets nothing on either table.
REVOKE UPDATE, DELETE ON claim_verifications, workpaper_versions FROM app_runtime;
