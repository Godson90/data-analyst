-- Every model and tool attempt is recorded, including failures (A2).
ALTER TABLE agent_steps ADD COLUMN error_class text;
ALTER TABLE agent_runs ADD COLUMN finished_at timestamptz;
UPDATE agent_runs SET finished_at = updated_at
 WHERE finished_at IS NULL
   AND (error IS NOT NULL OR EXISTS (SELECT 1 FROM dossiers d WHERE d.run_id = agent_runs.run_id));
GRANT SELECT (run_id, finished_at) ON agent_runs TO mcp_reader;
