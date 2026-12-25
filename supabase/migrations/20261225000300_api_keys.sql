-- Keys for the app's own API (design §16, KEY-01 to KEY-10): a person makes one, and a program that sends it reads the
-- API with that person's rights, in one context, and changes nothing (app/modules/api_keys).
--
-- A row holds the SHA-256 of a key, never its text. It belongs to one user and one context: the personal one (org_id
-- NULL) or one organization. The API's role reads, adds and revokes the caller's own rows of the transaction's context,
-- in the form of the module template: CASE on the context, and every app.ctx_*() call in (SELECT ...), so each runs
-- once per statement (tests/integration/test_policy_plans.py). The worker's role reads a key by its hash, since a
-- request with a key has no context yet, notes when it was used, revokes the keys of a user for the operator
-- (python -m app.cli api-keys revoke), and deletes a deleted user's keys (tests/integration/test_api_keys_rls.py pins
-- who reaches what).
--
-- A deleted user or organization is first only marked (deleted_at); a key of theirs is refused from then on, a deleted
-- user's rows are deleted by the outbox handler, and every row goes when the user or organization is erased (ON DELETE
-- CASCADE, docs/data-inventory.md).
--
-- MIG-02: expand. A new table, which the release before this one does not use, so that release keeps working while
-- this applies. Apply it before deploying the release that uses it.

CREATE TABLE app.api_keys (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id      uuid NOT NULL REFERENCES app.users (id) ON DELETE CASCADE,
  -- NULL for the personal context.
  org_id       uuid REFERENCES app.organizations (id) ON DELETE CASCADE,
  name         text NOT NULL CHECK (length(name) BETWEEN 1 AND 100),
  key_hash     bytea NOT NULL CHECK (octet_length(key_hash) = 32),
  -- The first characters of the key's random part, so that its owner can tell keys apart.
  hint         text NOT NULL CHECK (hint ~ '^[0-9A-Za-z]{4}$'),
  -- Read permissions only: a key changes nothing.
  permissions  text[] NOT NULL CHECK (
    cardinality(permissions) BETWEEN 1 AND 20 AND array_position(permissions, NULL) IS NULL
    AND array_to_string(permissions, ' ') ~ '^[a-z][a-z0-9_]*:read( [a-z][a-z0-9_]*:read)*$'
  ),
  created_at   timestamptz NOT NULL DEFAULT now(),
  -- At most 365 days, written in hours: a day of a calendar can have 23 or 25 of them.
  expires_at   timestamptz NOT NULL CHECK (expires_at > created_at AND expires_at <= created_at + interval '8760 hours'),
  last_used_at timestamptz,
  revoked_at   timestamptz,
  CONSTRAINT api_keys_hash_once UNIQUE (key_hash)
);
-- A user's keys in a context (the list, and the count of the live ones), and the cascade from users; the other index
-- serves the cascade from organizations.
CREATE INDEX api_keys_owner_idx ON app.api_keys (user_id, org_id, created_at DESC, id DESC);
CREATE INDEX api_keys_org_idx ON app.api_keys (org_id) WHERE org_id IS NOT NULL;

ALTER TABLE app.api_keys ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.api_keys FORCE ROW LEVEL SECURITY;

-- Requests (app_api): the caller's own keys of the transaction's context. Nothing deletes one, and only its
-- revocation is written after it is made, once.
GRANT SELECT, INSERT ON app.api_keys TO app_api;
GRANT UPDATE (revoked_at) ON app.api_keys TO app_api;
CREATE POLICY api_keys_api_select ON app.api_keys FOR SELECT TO app_api
  USING (
    user_id = (SELECT app.ctx_user_id()) AND CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships membership
        WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
    END
  );
CREATE POLICY api_keys_api_insert ON app.api_keys FOR INSERT TO app_api
  WITH CHECK (
    revoked_at IS NULL AND last_used_at IS NULL
    AND user_id = (SELECT app.ctx_user_id()) AND CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships membership
        WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
    END
  );
CREATE POLICY api_keys_api_revoke ON app.api_keys FOR UPDATE TO app_api
  USING (
    revoked_at IS NULL
    AND user_id = (SELECT app.ctx_user_id()) AND CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships membership
        WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
    END
  )
  WITH CHECK (
    revoked_at IS NOT NULL
    AND user_id = (SELECT app.ctx_user_id()) AND CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships membership
        WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
    END
  );

-- System work (app_worker): the sign-in looks a key up by its hash and notes its use, the operator revokes a user's
-- keys, and a deleted user's keys go. A revoked key is beyond its update, so nothing it does makes one work again.
GRANT SELECT, DELETE ON app.api_keys TO app_worker;
GRANT UPDATE (last_used_at, revoked_at) ON app.api_keys TO app_worker;
CREATE POLICY api_keys_worker_select ON app.api_keys FOR SELECT TO app_worker USING (true);
CREATE POLICY api_keys_worker_update ON app.api_keys FOR UPDATE TO app_worker
  USING (revoked_at IS NULL) WITH CHECK (true);
CREATE POLICY api_keys_worker_delete ON app.api_keys FOR DELETE TO app_worker USING (true);
