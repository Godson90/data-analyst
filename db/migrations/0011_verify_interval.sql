-- The scan interval the verifier ran with, so a process configured differently can tell its
-- freshness window does not match the verifier's. NULL on rows written before this column.
ALTER TABLE audit_verify_status ADD COLUMN interval_seconds double precision;
