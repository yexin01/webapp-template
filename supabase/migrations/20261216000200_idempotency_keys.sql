-- The responses of creates sent with an Idempotency-Key, kept 24 hours (API-05).
--
-- A create that carries the header writes its row in the request's own transaction, next to what it creates, so the
-- two commit together or not at all (app/kernel/http/idempotency.py). The same key sent again by the same user, in
-- the same context, to the same method and route, gets the stored status and body back, marked as a replay, and
-- nothing is created a second time. The same key with a different request is refused, and so is a request whose
-- first attempt is still running: it holds a transaction-level advisory lock on the key until it ends, so nothing
-- here waits. A create that fails stores nothing, so sending it again runs it again.
--
-- expires_at is set by the application's clock, 24 hours after created_at. The prune-expired job deletes the rows
-- past it, and a request that finds an expired row for its key deletes it and runs as if it were new.
--
-- A stored body is the response the client received, so it can hold personal data (a project's name). Requests read
-- and write only their own rows in their own context, nobody updates a row, and the worker reads two columns only:
-- what the prune needs.
--
-- MIG-02: expand. A new table, which the release before this one does not use, so that release keeps working while
-- this applies. Apply it before deploying the release that uses it: until then, that release's readiness check
-- reports the database as not migrated (the table is one of the kernel's), and a create sent with the header fails
-- with a 500 and stores nothing, while creates without it work as before.

CREATE TABLE app.idempotency_keys (
  id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  user_id         uuid NOT NULL REFERENCES app.users (id) ON DELETE CASCADE,
  org_id          uuid REFERENCES app.organizations (id) ON DELETE CASCADE,
  method          text NOT NULL CHECK (method IN ('POST', 'PUT', 'PATCH', 'DELETE')),
  route           text NOT NULL CHECK (length(route) BETWEEN 1 AND 255),
  -- 1 to 255 visible ASCII characters, as the API accepts it.
  idempotency_key text NOT NULL CHECK (length(idempotency_key) BETWEEN 1 AND 255 AND idempotency_key ~ '^[!-~]+$'),
  -- SHA-256 of the request's canonical form: its path parameters, query and JSON body.
  fingerprint     bytea NOT NULL CHECK (octet_length(fingerprint) = 32),
  status          bigint NOT NULL CHECK (status BETWEEN 200 AND 299),
  body            text NOT NULL,
  created_at      timestamptz NOT NULL,
  expires_at      timestamptz NOT NULL,
  CONSTRAINT idempotency_keys_lifetime CHECK (expires_at > created_at AND expires_at - created_at <= interval '24 hours'),
  -- One row per key, user, context (no organization counts as one), method and route.
  CONSTRAINT idempotency_keys_one_per_key UNIQUE NULLS NOT DISTINCT (user_id, org_id, method, route, idempotency_key)
);
-- The prune reads the oldest rows first.
CREATE INDEX idempotency_keys_expires_idx ON app.idempotency_keys (expires_at);

ALTER TABLE app.idempotency_keys ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.idempotency_keys FORCE ROW LEVEL SECURITY;

-- Requests: their own rows in their own context. A row of an organization needs a current membership of the caller,
-- as the organization's own resources do; the check compares with (SELECT app.ctx_org_id()), so it runs once per
-- statement (tests/integration/test_policy_plans.py). One policy per command, and no UPDATE: a stored response is
-- never changed, only deleted (an expired one, by the request that replaces it) or pruned.
GRANT SELECT, INSERT, DELETE ON app.idempotency_keys TO app_api;
CREATE POLICY idempotency_keys_api_select ON app.idempotency_keys FOR SELECT TO app_api
  USING (
    user_id = (SELECT app.ctx_user_id()) AND CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships membership
        WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
    END
  );
CREATE POLICY idempotency_keys_api_insert ON app.idempotency_keys FOR INSERT TO app_api
  WITH CHECK (
    user_id = (SELECT app.ctx_user_id()) AND CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships membership
        WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
    END
  );
CREATE POLICY idempotency_keys_api_delete ON app.idempotency_keys FOR DELETE TO app_api
  USING (
    user_id = (SELECT app.ctx_user_id()) AND CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships membership
        WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
    END
  );

-- The prune-expired job (the worker): it finds expired rows by id and expires_at, and deletes them. It never reads who
-- a row belongs to, its key or its body.
GRANT SELECT (id, expires_at), DELETE ON app.idempotency_keys TO app_worker;
CREATE POLICY idempotency_keys_worker_select ON app.idempotency_keys FOR SELECT TO app_worker USING (true);
CREATE POLICY idempotency_keys_worker_delete ON app.idempotency_keys FOR DELETE TO app_worker USING (true);
