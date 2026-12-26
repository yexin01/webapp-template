-- API keys (KEY-01 to KEY-12): a user's key lets a program call the API in their name.
--
-- A key belongs to one user, for one context: their personal one (org_id null) or one organization. It is never a
-- member of anything: what it may do is read from the user's membership at each request (TEN-07), so the table holds
-- no role. Of the key itself only its SHA-256 is stored, with the characters that tell one from another on a list;
-- neither role that serves requests or jobs can read the digest.
--
-- A request's key is looked up before any context exists, which row-level security would answer with nothing.
-- app.find_api_key is the one way through: it returns the row of one digest, and runs as app_api_key_lookup, a role
-- that nothing logs in as, that owns this function alone, and whose policies show it the presented digest's key, its
-- user and its organization. tests/integration/test_api_keys_rls.py pins who may do what.
--
-- MIG-02: additive. It creates a role, a table, a function and policies, and changes nothing existing (the outbox
-- policy it adds widens nothing that exists: policies of one command are ORed).

-- ---------------------------------------------------------------------------
-- The table
-- ---------------------------------------------------------------------------

CREATE TABLE app.api_keys (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id       uuid NOT NULL REFERENCES app.users (id) ON DELETE CASCADE,
  -- Null: a key for the user's personal context.
  org_id        uuid REFERENCES app.organizations (id) ON DELETE CASCADE,
  name          text NOT NULL CHECK (length(name) BETWEEN 1 AND 120),
  -- Names of permissions (<resource>:<verb>), chosen among those the user held when the key was made.
  scopes        text[] NOT NULL CHECK (cardinality(scopes) BETWEEN 1 AND 100),
  key_digest    bytea NOT NULL CONSTRAINT api_keys_digest UNIQUE CHECK (octet_length(key_digest) = 32),
  key_start     text NOT NULL CHECK (length(key_start) = 8),
  key_last_four text NOT NULL CHECK (length(key_last_four) = 4),
  created_at    timestamptz NOT NULL DEFAULT now(),
  expires_at    timestamptz NOT NULL,
  -- Written at most once in five minutes (KEY-08).
  last_used_at  timestamptz,
  -- 366 days, in hours: days added to a timestamptz follow the session's time zone, hours do not.
  CONSTRAINT api_keys_lifetime CHECK (expires_at > created_at AND expires_at <= created_at + interval '8784 hours')
);
CREATE INDEX api_keys_user_page_idx ON app.api_keys (user_id, org_id, created_at DESC, id DESC);
CREATE INDEX api_keys_org_page_idx ON app.api_keys (org_id, created_at DESC, id DESC) WHERE org_id IS NOT NULL;
-- What the prune-api-keys job looks for.
CREATE INDEX api_keys_expiry_idx ON app.api_keys (expires_at);

ALTER TABLE app.api_keys ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.api_keys FORCE ROW LEVEL SECURITY;

-- ---------------------------------------------------------------------------
-- Requests (app_api): a user's own keys in the context of the request; in an organization, its administrators see and
-- revoke every member's. No request changes a key once made, and none reads a digest.
-- ---------------------------------------------------------------------------

GRANT SELECT (id, user_id, org_id, name, scopes, key_start, key_last_four, created_at, expires_at, last_used_at)
  ON app.api_keys TO app_api;
GRANT INSERT (id, user_id, org_id, name, scopes, key_digest, key_start, key_last_four, created_at, expires_at)
  ON app.api_keys TO app_api;
GRANT DELETE ON app.api_keys TO app_api;

CREATE POLICY api_keys_api_select ON app.api_keys FOR SELECT TO app_api
  USING (
    CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL AND user_id = (SELECT app.ctx_user_id())
      ELSE org_id = (SELECT app.ctx_org_id())
        AND EXISTS (
          SELECT 1 FROM app.organization_memberships membership
          WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
        AND (user_id = (SELECT app.ctx_user_id()) OR EXISTS (
          SELECT 1 FROM app.organization_memberships administrator
          WHERE administrator.org_id = (SELECT app.ctx_org_id())
            AND administrator.user_id = (SELECT app.ctx_user_id()) AND administrator.role = 'admin'))
    END
  );
CREATE POLICY api_keys_api_insert ON app.api_keys FOR INSERT TO app_api
  WITH CHECK (
    user_id = (SELECT app.ctx_user_id()) AND CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships membership
        WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
    END
  );
CREATE POLICY api_keys_api_delete ON app.api_keys FOR DELETE TO app_api
  USING (
    CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL AND user_id = (SELECT app.ctx_user_id())
      ELSE org_id = (SELECT app.ctx_org_id())
        AND EXISTS (
          SELECT 1 FROM app.organization_memberships membership
          WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
        AND (user_id = (SELECT app.ctx_user_id()) OR EXISTS (
          SELECT 1 FROM app.organization_memberships administrator
          WHERE administrator.org_id = (SELECT app.ctx_org_id())
            AND administrator.user_id = (SELECT app.ctx_user_id()) AND administrator.role = 'admin'))
    END
  );

-- ---------------------------------------------------------------------------
-- System work (app_worker): the note of a key's use, a deleted user's keys, and the prune
-- ---------------------------------------------------------------------------

GRANT SELECT (id, user_id, expires_at, last_used_at) ON app.api_keys TO app_worker;
GRANT UPDATE (last_used_at) ON app.api_keys TO app_worker;
GRANT DELETE ON app.api_keys TO app_worker;
CREATE POLICY api_keys_worker_select ON app.api_keys FOR SELECT TO app_worker USING (true);
CREATE POLICY api_keys_worker_update ON app.api_keys FOR UPDATE TO app_worker USING (true) WITH CHECK (true);
CREATE POLICY api_keys_worker_delete ON app.api_keys FOR DELETE TO app_worker USING (true);

-- A new key tells its user (KEY-10): the request records the event, and the worker sends the notice.
CREATE POLICY api_keys_outbox_api_insert ON app.outbox FOR INSERT TO app_api
  WITH CHECK (
    (SELECT app.ctx_user_id()) IS NOT NULL AND status = 'pending' AND attempts = 0
    AND event_type IN ('api_keys.created')
  );

-- ---------------------------------------------------------------------------
-- The lookup of one key by its digest (KEY-04)
-- ---------------------------------------------------------------------------

-- Created like app_membership_lock (20261212000100): without LOGIN or a password, only when missing, and checked at
-- the end of this file.
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_api_key_lookup') THEN
    BEGIN
      CREATE ROLE app_api_key_lookup NOLOGIN NOINHERIT NOSUPERUSER NOBYPASSRLS NOCREATEROLE NOCREATEDB NOREPLICATION;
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
  EXECUTE format('GRANT app_api_key_lookup TO %I', current_user);
END
$$;

GRANT USAGE ON SCHEMA app TO app_api_key_lookup;
GRANT SELECT (id, user_id, org_id, scopes, key_digest, expires_at, last_used_at) ON app.api_keys
  TO app_api_key_lookup;
GRANT SELECT (id, clerk_user_id, deleted_at) ON app.users TO app_api_key_lookup;
GRANT SELECT (id, clerk_org_id, deleted_at) ON app.organizations TO app_api_key_lookup;

-- The function names the digest it was given in app.key_digest, for the transaction: without it, or with another one,
-- the role sees no key, and so no user and no organization.
CREATE POLICY api_keys_lookup_select ON app.api_keys FOR SELECT TO app_api_key_lookup
  USING (key_digest = (SELECT decode(current_setting('app.key_digest', true), 'hex')));
CREATE POLICY users_key_lookup_select ON app.users FOR SELECT TO app_api_key_lookup
  USING (EXISTS (SELECT 1 FROM app.api_keys k WHERE k.user_id = users.id));
CREATE POLICY organizations_key_lookup_select ON app.organizations FOR SELECT TO app_api_key_lookup
  USING (EXISTS (SELECT 1 FROM app.api_keys k WHERE k.org_id = organizations.id));

-- One row or none: no key of a deleted user or of a deleted organization.
CREATE FUNCTION app.find_api_key(p_digest bytea)
  RETURNS TABLE (
    key_id uuid, external_user_id text, external_org_id text, scopes text[], key_digest bytea, expires_at timestamptz,
    last_used_at timestamptz
  )
  LANGUAGE plpgsql SECURITY DEFINER
  SET search_path = ''
  AS $$
BEGIN
  PERFORM pg_catalog.set_config('app.key_digest', pg_catalog.encode(p_digest, 'hex'), true);
  RETURN QUERY
    SELECT k.id, u.clerk_user_id, o.clerk_org_id, k.scopes, k.key_digest, k.expires_at, k.last_used_at
    FROM app.api_keys k
    JOIN app.users u ON u.id = k.user_id AND u.deleted_at IS NULL
    LEFT JOIN app.organizations o ON o.id = k.org_id
    WHERE k.key_digest = p_digest AND (k.org_id IS NULL OR (o.id IS NOT NULL AND o.deleted_at IS NULL));
  PERFORM pg_catalog.set_config('app.key_digest', '', true);
END
$$;
REVOKE ALL ON FUNCTION app.find_api_key(bytea) FROM PUBLIC;
-- The lookup runs before any context, as system work does: the request role gets no way to call it.
GRANT EXECUTE ON FUNCTION app.find_api_key(bytea) TO app_worker;

-- Without superuser rights, the new owner needs CREATE on the schema, as in the core schema's hand-over.
GRANT CREATE ON SCHEMA app TO app_api_key_lookup;
ALTER FUNCTION app.find_api_key(bytea) OWNER TO app_api_key_lookup;
REVOKE CREATE ON SCHEMA app FROM app_api_key_lookup;

-- ---------------------------------------------------------------------------
-- The owner check
-- ---------------------------------------------------------------------------

-- As for app.lock_my_membership (20261212000100): stop while the function's owner is a superuser, has BYPASSRLS or
-- LOGIN, is a runtime role, or is a role a runtime role can act as, naming each problem and its fix. Keep this the
-- last statement of the file: tests/integration/test_api_keys_rls.py runs it on its own.
DO $$
DECLARE
  owner_oid oid;
  o record;
  r record;
  grants text;
  problems text[] := '{}';
BEGIN
  SELECT p.proowner INTO owner_oid FROM pg_proc p WHERE p.oid = 'app.find_api_key(bytea)'::regprocedure;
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

  FOR r IN
    SELECT oid, rolname FROM pg_roles WHERE rolname IN ('app_api', 'app_worker', 'app_login') ORDER BY rolname
  LOOP
    IF r.oid = owner_oid THEN
      problems := array_append(problems, format(
        '%I owns app.find_api_key (ALTER FUNCTION app.find_api_key(bytea) OWNER TO app_api_key_lookup)', r.rolname));
      CONTINUE;
    END IF;
    SELECT string_agg(format('%I', g.rolname), ', ' ORDER BY g.rolname) INTO grants
    FROM pg_roles g
    WHERE EXISTS (SELECT 1 FROM pg_auth_members m WHERE m.roleid = g.oid AND m.member = r.oid)
      AND pg_has_role(g.oid, owner_oid, 'MEMBER');
    IF grants IS NOT NULL THEN
      problems := array_append(problems, format(
        '%I can act as %I, the owner of app.find_api_key, through its membership in %s (REVOKE %3$s FROM %1$I)',
        r.rolname, o.rolname, grants));
    END IF;
  END LOOP;

  IF cardinality(problems) > 0 THEN
    RAISE EXCEPTION 'unsafe owner of app.find_api_key: %', array_to_string(problems, '; ')
      USING DETAIL = 'app.find_api_key runs with its owner''s rights (SECURITY DEFINER), and its owner can change '
                     'what it does or drop it, as can a role that can act as the owner. Row-level security does not '
                     'apply to a superuser or to a role with BYPASSRLS. Nothing logs in as the owner.',
            HINT = 'Fix each problem as shown, then run the migrations again.';
  END IF;
END
$$;
