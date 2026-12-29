-- Traceability (T1-T3): every case points at the data extract it came from, and every agent
-- run records the graph version, prompt hashes and models it ran with.
CREATE TABLE data_extracts (
    extract_id     uuid PRIMARY KEY,
    source         text NOT NULL,
    as_of          date NOT NULL,
    row_counts     jsonb NOT NULL,
    control_totals jsonb NOT NULL,
    input_sha256   jsonb NOT NULL,
    tie_out        jsonb NOT NULL,
    loaded_by      text NOT NULL,
    loaded_at      timestamptz NOT NULL
);
-- app_runtime gets DML through 0012's default privileges; mcp_reader gets nothing here.
ALTER TABLE cases ADD COLUMN extract_id uuid REFERENCES data_extracts (extract_id);
ALTER TABLE agent_runs ADD COLUMN provenance jsonb;
