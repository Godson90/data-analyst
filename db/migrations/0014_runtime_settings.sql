-- Operator-changeable runtime switches, read on every use (S4). mcp_reader gets nothing;
-- app_runtime is covered by the default privileges from 0012.
CREATE TABLE runtime_settings (
    key        text PRIMARY KEY,
    value      jsonb NOT NULL,
    updated_by text NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);
GRANT SELECT, INSERT, UPDATE, DELETE ON runtime_settings TO app_runtime;
