-- The synthetic-data attestation a dev extract was loaded under (S3). Nullable and not
-- backfilled: existing rows are left as they are.
ALTER TABLE data_extracts ADD COLUMN attestation_sha256 text;
