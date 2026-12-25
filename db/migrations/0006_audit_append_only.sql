-- audit_log is append-only: refuse UPDATE and DELETE (TRUNCATE is deliberately not blocked).
-- This stops application bugs and ordinary SQL sessions from rewriting history. It is not a
-- hard control: the table owner or a superuser can disable or drop the trigger, or run with
-- session_replication_role = replica, which is why AuditLog.verify() (hash chain, stored
-- head and per-row kind check) and the external WORM export remain the controls.
CREATE FUNCTION audit_log_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'audit_log is append-only';
END;
$$;

CREATE TRIGGER audit_log_append_only
    BEFORE UPDATE OR DELETE ON audit_log
    FOR EACH ROW EXECUTE FUNCTION audit_log_append_only();
