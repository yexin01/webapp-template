-- Run after a logical restore (pg_restore --no-owner), as the role that restored: the migration role.
--
-- A restore must not recreate owners: on a server where the restoring role is not a superuser (Supabase's
-- postgres), ALTER ... OWNER to another role is refused, because that role lacks CREATE on schema app, which a
-- dump records only in its final state (no CREATE). Everything is owned by the restoring role instead, and this
-- file gives back the objects that must not be owned by it, as the migrations do: a SECURITY DEFINER function
-- runs with its owner's rights. The roles must exist before the restore (docs/operations.md).
--
-- Keep it in step with the migrations: apps/api/tests/integration/test_restore_procedure.py fails when a
-- migration hands an object to another role that is not added here, and scripts/restore-drill.mjs compares owners
-- and privileges after running it.

-- 20261212000100_narrower_runtime_privileges.sql
GRANT CREATE ON SCHEMA app TO app_membership_lock;
ALTER FUNCTION app.lock_my_membership(uuid) OWNER TO app_membership_lock;
REVOKE CREATE ON SCHEMA app FROM app_membership_lock;
-- pack:files:start
-- 20261222000200_files.sql. A dump taken before that migration has no such function.
DO $$
BEGIN
  IF to_regprocedure('app.queue_file_deletion()') IS NOT NULL THEN
    GRANT CREATE ON SCHEMA app TO app_file_queue;
    ALTER FUNCTION app.queue_file_deletion() OWNER TO app_file_queue;
    REVOKE CREATE ON SCHEMA app FROM app_file_queue;
  END IF;
END
$$;
-- pack:files:end
-- pack:api-keys:start
-- 20261226000100_api_keys.sql. A dump taken before that migration has no such function.
DO $$
BEGIN
  IF to_regprocedure('app.find_api_key(bytea)') IS NOT NULL THEN
    GRANT CREATE ON SCHEMA app TO app_api_key_lookup;
    ALTER FUNCTION app.find_api_key(bytea) OWNER TO app_api_key_lookup;
    REVOKE CREATE ON SCHEMA app FROM app_api_key_lookup;
  END IF;
END
$$;
-- pack:api-keys:end
-- pack:backoffice:start
-- 20261226000400_backoffice.sql. A dump taken before that migration has no such function.
DO $$
BEGIN
  IF to_regprocedure('app.applied_migrations()') IS NOT NULL THEN
    GRANT CREATE ON SCHEMA app TO app_ledger_reader;
    ALTER FUNCTION app.applied_migrations() OWNER TO app_ledger_reader;
    REVOKE CREATE ON SCHEMA app FROM app_ledger_reader;
  END IF;
END
$$;
-- pack:backoffice:end
