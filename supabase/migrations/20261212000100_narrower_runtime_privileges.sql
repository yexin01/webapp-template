-- Narrower privileges for the runtime roles (DB-06, DB-11). Who may do what, in four parts:
--
--   1. app.lock_my_membership gets an owner of its own, app_membership_lock: a NOLOGIN role that no runtime role
--      can act as. Owned by app_worker, the function could be changed or dropped by any SQL run as the worker.
--   2. app_worker loses what no worker path uses: its read of app.projects (the example module's tenant table),
--      and UPDATE on the columns of app.users it never writes. Of a user, the worker writes three stamps.
--   3. A request (app_api) may append only the event types requests record. Handlers act on an event after commit,
--      as the worker: billing ends the subscription of the user an identity.user_deleted names (BILL-16), so a
--      request that could append one could end anyone's subscription.
--   4. An audit entry a request writes names the organization the request resolved (none in a personal request),
--      not any organization: requests write it from the context (kernel/application/tenant_writes.py).
--
-- MIG-02: destructive in that rule's sense, because it drops a policy (projects_worker_select) and revokes
-- privileges, so the rule's four requirements apply, a verified backup among them, although it rewrites no data and
-- drops no column or table. The code of this repository needs no expand step: the release before it uses none of
-- what it takes away, so it may be applied while that release still runs, before or after the deploy.
-- It takes ACCESS EXCLUSIVE locks on app.organization_memberships, app.organizations, app.projects, app.outbox, and
-- app.audit_log, each held until it commits: a few milliseconds of work, but a long transaction on one of them
-- makes it wait, up to the runner's lock_timeout, and requests on that table wait behind it. Run it again if it
-- gives up.
--
-- A module made with `pnpm new:module` before this migration records `<module>.created` in its create request, so for
-- that module this migration is the contract step. Apply the outbox policy the module template now writes for it
-- (scripts/templates/module/migration.sql.tmpl) first, or its create requests are refused once this one is applied.
--
-- A migration role that is neither a superuser nor BYPASSRLS read app.projects through app_worker's policy, which
-- this migration drops (20261207000120 says why such a role is a member of app_worker). From here on it reads no row
-- there, and no error says so. A later migration that reads or changes app.projects, or the table of a module made
-- from now on, runs as a role that bypasses row-level security, or adds a policy for its own role first.

-- ---------------------------------------------------------------------------
-- 1. The owner of app.lock_my_membership
-- ---------------------------------------------------------------------------

-- Created like app_login: without LOGIN or a password, so the migration holds no secret, and only when missing. A
-- role that already exists keeps its attributes and memberships: the check at the end of this file stops while
-- one would make it unsafe.
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_membership_lock') THEN
    BEGIN
      CREATE ROLE app_membership_lock NOLOGIN NOINHERIT NOSUPERUSER NOBYPASSRLS NOCREATEROLE NOCREATEDB NOREPLICATION;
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
  EXECUTE format('GRANT app_membership_lock TO %I', current_user);
END
$$;

-- What the function reads, and nothing more. FOR SHARE needs UPDATE on a column of the row it locks: the owner
-- holds UPDATE on verified_at, and its UPDATE policy lets it lock only the caller's rows and refuses every new
-- row, so it can lock a membership but never change one.
GRANT USAGE ON SCHEMA app TO app_membership_lock;
GRANT SELECT (org_id, user_id, role), UPDATE (verified_at) ON app.organization_memberships TO app_membership_lock;
GRANT SELECT (id, deleted_at) ON app.organizations TO app_membership_lock;

-- The caller's memberships and their organizations only (the function reads one of each).
CREATE POLICY memberships_lock_select ON app.organization_memberships FOR SELECT TO app_membership_lock
  USING (user_id = (SELECT app.ctx_user_id()));
CREATE POLICY memberships_lock_update ON app.organization_memberships FOR UPDATE TO app_membership_lock
  USING (user_id = (SELECT app.ctx_user_id()))
  WITH CHECK (false);
CREATE POLICY organizations_lock_select ON app.organizations FOR SELECT TO app_membership_lock
  USING (EXISTS (
    SELECT 1 FROM app.organization_memberships m
    WHERE m.org_id = organizations.id AND m.user_id = (SELECT app.ctx_user_id())));

-- Without superuser rights, the new owner needs CREATE on the schema, as in the core schema's hand-over. EXECUTE
-- stays with app_api: the owner's own entry and app_api's move to the new owner, and app_worker keeps none.
GRANT CREATE ON SCHEMA app TO app_membership_lock;
ALTER FUNCTION app.lock_my_membership(uuid) OWNER TO app_membership_lock;
REVOKE CREATE ON SCHEMA app FROM app_membership_lock;

-- ---------------------------------------------------------------------------
-- 2. What the worker role keeps
-- ---------------------------------------------------------------------------

-- No webhook, job, synchronization, or outbox handler reads a tenant's resources. A module whose system work
-- needs them grants that in its own migration.
REVOKE SELECT ON app.projects FROM app_worker;
DROP POLICY projects_worker_select ON app.projects;

-- Of a user, the worker writes when a membership read was taken and whether the user then holds a membership (a
-- refresh, a user's deletion), and when the reconcile job last tried the user (identity/adapters/repository.py).
-- It still creates users (INSERT) and reads them. Revoking UPDATE on the table revokes it on every column too,
-- memberships_checked_at among them, so the three are granted again in the same transaction.
REVOKE UPDATE ON app.users FROM app_worker;
GRANT UPDATE (memberships_verified_at, memberships_checked_at, has_memberships) ON app.users TO app_worker;

-- ---------------------------------------------------------------------------
-- 3. The events a request may append
-- ---------------------------------------------------------------------------

-- The event types requests record: projects.created (ProjectService.create). identity.user_deleted and
-- billing.entitlement_changed are recorded by system work, as the worker, whose policy is unchanged. A module that
-- records an event type in a request adds a policy of its own that lists it, as the module template does;
-- tests/integration/test_rls.py compares the policies with the event types the modules declare.
ALTER POLICY outbox_api_insert ON app.outbox
  WITH CHECK (
    (SELECT app.ctx_user_id()) IS NOT NULL AND status = 'pending' AND attempts = 0
    AND event_type IN ('projects.created')
  );

-- ---------------------------------------------------------------------------
-- 4. The organization an audit entry names
-- ---------------------------------------------------------------------------

-- The context, not a membership: a write refused because the caller was removed from the organization meanwhile is
-- audited under that organization, and the entry must still commit.
ALTER POLICY audit_api_insert ON app.audit_log
  WITH CHECK (
    actor_user_id = (SELECT app.ctx_user_id()) AND org_id IS NOT DISTINCT FROM (SELECT app.ctx_org_id())
  );

-- ---------------------------------------------------------------------------
-- The owner check
-- ---------------------------------------------------------------------------

-- Stop while the function's owner is a superuser, has BYPASSRLS or LOGIN, is a runtime role, or is a role a runtime
-- role can act as, naming each problem and its fix. Roles are only read: a hosted provider may not allow changing
-- them. Keep this the last statement of the file: tests/integration/test_runtime_roles.py runs it on its own.
DO $$
DECLARE
  owner_oid oid;
  o record;
  r record;
  grants text;
  problems text[] := '{}';
BEGIN
  SELECT p.proowner INTO owner_oid FROM pg_proc p WHERE p.oid = 'app.lock_my_membership(uuid)'::regprocedure;
  SELECT rolname, rolsuper, rolbypassrls, rolcanlogin INTO o FROM pg_roles WHERE oid = owner_oid;
  IF o.rolsuper THEN
    problems := array_append(problems, format('%I is a superuser (ALTER ROLE %1$I NOSUPERUSER)', o.rolname));
  END IF;
  IF o.rolbypassrls THEN
    problems := array_append(problems, format('%I has BYPASSRLS (ALTER ROLE %1$I NOBYPASSRLS)', o.rolname));
  END IF;
  IF o.rolcanlogin THEN
    problems := array_append(problems, format('%I has LOGIN (ALTER ROLE %1$I NOLOGIN)', o.rolname));
  END IF;

  -- The roles the API logs in as or switches to. A member acts as the owner by inheriting its privileges, or
  -- without them by SET ROLE. Name the direct memberships: they are what to revoke.
  FOR r IN
    SELECT oid, rolname FROM pg_roles WHERE rolname IN ('app_api', 'app_worker', 'app_login') ORDER BY rolname
  LOOP
    IF r.oid = owner_oid THEN
      problems := array_append(problems, format(
        '%I owns app.lock_my_membership (ALTER FUNCTION app.lock_my_membership(uuid) OWNER TO app_membership_lock)',
        r.rolname));
      CONTINUE;
    END IF;
    SELECT string_agg(format('%I', g.rolname), ', ' ORDER BY g.rolname) INTO grants
    FROM pg_roles g
    WHERE EXISTS (SELECT 1 FROM pg_auth_members m WHERE m.roleid = g.oid AND m.member = r.oid)
      AND pg_has_role(g.oid, owner_oid, 'MEMBER');
    IF grants IS NOT NULL THEN
      problems := array_append(problems, format(
        '%I can act as %I, the owner of app.lock_my_membership, through its membership in %s (REVOKE %3$s FROM %1$I)',
        r.rolname, o.rolname, grants));
    END IF;
  END LOOP;

  IF cardinality(problems) > 0 THEN
    RAISE EXCEPTION 'unsafe owner of app.lock_my_membership: %', array_to_string(problems, '; ')
      USING DETAIL = 'app.lock_my_membership runs with its owner''s rights (SECURITY DEFINER), and its owner can '
                     'change what it does or drop it, as can a role that can act as the owner. Row-level security '
                     'does not apply to a superuser or to a role with BYPASSRLS. Nothing logs in as the owner.',
            HINT = 'Fix each problem as shown, then run the migrations again.';
  END IF;
END
$$;
