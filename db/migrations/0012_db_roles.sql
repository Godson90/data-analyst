-- Least-privilege roles (A1). Roles are cluster-wide, so creation is guarded; GRANTs are
-- per-database and are simply re-applied. Logins are provisioned by scripts/provision_db_roles.py.
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'mcp_reader') THEN
        CREATE ROLE mcp_reader NOLOGIN;
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'app_runtime') THEN
        CREATE ROLE app_runtime NOLOGIN;
    END IF;
END
$$;

REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO mcp_reader, app_runtime;

-- mcp_reader: source data and documents only, plus the finding column of cases.
DO $$
DECLARE t text;
BEGIN
    FOR t IN SELECT tablename FROM pg_tables
             WHERE schemaname = 'public' AND tablename LIKE 'src\_%'
    LOOP
        EXECUTE format('GRANT SELECT ON %I TO mcp_reader', t);
    END LOOP;
END
$$;
GRANT SELECT ON documents, document_pages TO mcp_reader;
GRANT SELECT (case_id, finding) ON cases TO mcp_reader;

-- app_runtime: DML on every app table, no DDL; audit_log is append-only here.
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO app_runtime;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO app_runtime;
REVOKE UPDATE, DELETE ON audit_log FROM app_runtime;
REVOKE INSERT, UPDATE, DELETE ON schema_migrations FROM app_runtime;

-- Later migrations' tables are covered for app_runtime only; mcp_reader needs explicit grants.
ALTER DEFAULT PRIVILEGES IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO app_runtime;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE ON SEQUENCES TO app_runtime;
