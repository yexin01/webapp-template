-- The operators' console (the backoffice pack; specification section 10.21).
--
-- It shows the system and no tenant's data, read as the worker role (app_worker), which already reads the outbox for
-- system work. Nothing here gives a request role (app_api) any privilege.

-- ---------------------------------------------------------------------------
-- The outbox
-- ---------------------------------------------------------------------------

-- The oldest pending event and the dead ones, newest first, without reading a large outbox: no index holds the dead,
-- and none orders the pending by when they happened. On a table that is already large, build it by hand with
-- CONCURRENTLY before this migration (docs/operations.md, "Migrations").
CREATE INDEX IF NOT EXISTS outbox_status_age_idx ON app.outbox (status, occurred_at, id)
  WHERE status IN ('pending', 'dead');

-- ---------------------------------------------------------------------------
-- How each job last ran
-- ---------------------------------------------------------------------------

-- One row per job, overwritten by each run, over HTTP or from the command line. app.job_runs is the HTTP guard's
-- lease and records no outcome. The error is its class and, for this application's own errors, its code: never a
-- message, which may hold what the job handled, and the checks keep any text that is not an identifier out.
CREATE TABLE app.job_outcomes (
  job_name    text PRIMARY KEY CHECK (job_name ~ '^[a-z][a-z0-9-]{1,40}$'),
  started_at  timestamptz NOT NULL,
  ended_at    timestamptz,
  outcome     text CHECK (outcome IN ('succeeded', 'failed')),
  error_type  text CHECK (error_type ~ '^[A-Za-z_][A-Za-z0-9_.]{0,79}$'),
  error_code  text CHECK (error_code ~ '^[A-Za-z_][A-Za-z0-9_.]{0,79}$'),
  CHECK ((ended_at IS NULL) = (outcome IS NULL))
);

ALTER TABLE app.job_outcomes ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.job_outcomes FORCE ROW LEVEL SECURITY;

GRANT SELECT, INSERT, UPDATE ON app.job_outcomes TO app_worker;
CREATE POLICY job_outcomes_worker ON app.job_outcomes FOR ALL TO app_worker USING (true) WITH CHECK (true);

-- ---------------------------------------------------------------------------
-- Which migrations this database applied
-- ---------------------------------------------------------------------------

-- The runner's ledger, public.app_schema_migrations, stays private: no runtime role holds a privilege on it. The worker
-- reads two of its columns through a function that runs as a role of its own, app_ledger_reader, which can read those
-- columns and nothing else. Created like app_membership_lock: without LOGIN or a password, and only when missing.
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_ledger_reader') THEN
    BEGIN
      CREATE ROLE app_ledger_reader NOLOGIN NOINHERIT NOSUPERUSER NOBYPASSRLS NOCREATEROLE NOCREATEDB NOREPLICATION;
    EXCEPTION WHEN duplicate_object OR unique_violation THEN
      NULL; -- created by a migration run on another database of this server
    END;
  END IF;
END
$$;

-- The migration role hands the function to it below, which a role that is not a superuser may do only for a role
-- it can SET ROLE to. Named, never CURRENT_USER (see the first migration).
DO $$
BEGIN
  EXECUTE format('GRANT app_ledger_reader TO %I', current_user);
END
$$;

GRANT USAGE ON SCHEMA app TO app_ledger_reader;
GRANT SELECT (version, applied_at) ON public.app_schema_migrations TO app_ledger_reader;
-- The ledger has row-level security and no policy, so that no role but its owner reads a row without one.
CREATE POLICY app_schema_migrations_reader ON public.app_schema_migrations FOR SELECT TO app_ledger_reader
  USING (true);

-- Newest first, and bounded: a ledger grows by one row a migration.
CREATE FUNCTION app.applied_migrations() RETURNS TABLE (version text, applied_at timestamptz)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = '' AS $$
  SELECT m.version, m.applied_at FROM public.app_schema_migrations AS m ORDER BY m.version DESC LIMIT 1000
$$;
REVOKE EXECUTE ON FUNCTION app.applied_migrations() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.applied_migrations() TO app_worker;

-- Without superuser rights, the new owner needs CREATE on the schema, as in the core schema's hand-over.
GRANT CREATE ON SCHEMA app TO app_ledger_reader;
ALTER FUNCTION app.applied_migrations() OWNER TO app_ledger_reader;
REVOKE CREATE ON SCHEMA app FROM app_ledger_reader;
