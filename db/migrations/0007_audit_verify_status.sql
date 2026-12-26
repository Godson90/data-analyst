-- One-row result of the out-of-process full audit-chain scan (db/verify_audit.py).
-- API workers read it so they never run the full scan themselves; a bad result is sticky.
CREATE TABLE audit_verify_status (
    id int PRIMARY KEY CHECK (id = 1),
    ok boolean NOT NULL,
    first_bad_seq bigint,
    rows_checked bigint NOT NULL,
    head_seq bigint NOT NULL,
    checked_at timestamptz NOT NULL
);
