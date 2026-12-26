-- Found by the Plan B load test: loading one case seq-scanned case_notes and case_history
-- (WHERE case_id = ...), so every case read slowed as notes accumulated.
CREATE INDEX case_notes_case_id ON case_notes (case_id, id);
CREATE INDEX case_history_case_id ON case_history (case_id, id);
