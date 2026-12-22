-- Outgoing webhooks (design §12, HOOK-01 to HOOK-08): the addresses a customer registers, and what is sent to them.
--
-- An endpoint belongs to exactly one user or one organization, as a project does (DB-06), and its owner's deletion
-- takes it with them (ON DELETE CASCADE, where app.projects refuses). No secret is stored: a signature's key is
-- derived from a key of the deployment, the endpoint and secret_version (HOOK-03).
--
-- Unlike a project, both tables are also read and written by system work: the outbox handlers that fan an event out
-- and send it, the job that prunes deliveries, and the handler that forgets a deleted user's endpoints. app_worker
-- holds only the columns that work writes (tests/integration/test_outgoing_webhooks_rls.py pins the list): it can
-- turn an endpoint off, and cannot change its address, its events or its owner.
--
-- MIG-02: additive. It creates two tables, a function and policies, and changes nothing existing.

CREATE TABLE app.webhook_endpoints (
  id                    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id                uuid REFERENCES app.organizations (id) ON DELETE CASCADE,
  owner_user_id         uuid REFERENCES app.users (id) ON DELETE CASCADE,
  created_by            uuid REFERENCES app.users (id) ON DELETE SET NULL,
  url                   text NOT NULL CHECK (length(url) <= 2048 AND starts_with(url, 'https://')),
  events                text[] NOT NULL CHECK (cardinality(events) BETWEEN 1 AND 100),
  -- Null while the endpoint is on.
  disabled_reason       text CHECK (disabled_reason IN ('owner', 'gone', 'failing')),
  disabled_at           timestamptz,
  -- The run of deliveries that have failed since the last one that arrived.
  consecutive_failures  bigint  NOT NULL DEFAULT 0 CHECK (consecutive_failures >= 0),
  failing_since         timestamptz,
  secret_version        bigint  NOT NULL DEFAULT 1 CHECK (secret_version >= 1),
  -- Until then the secret before the current one signs too.
  previous_secret_until timestamptz,
  -- One more at each change of the address or the events: a form filled before it cannot save over it.
  revision              bigint  NOT NULL DEFAULT 1 CHECK (revision >= 1),
  -- Set when an attempt ends without an answer: until then the server sends it nothing of its own accord.
  paused_until          timestamptz,
  created_at            timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT webhook_endpoints_single_tenant CHECK ((org_id IS NULL) <> (owner_user_id IS NULL)),
  CONSTRAINT webhook_endpoints_disabled CHECK ((disabled_reason IS NULL) = (disabled_at IS NULL)),
  CONSTRAINT webhook_endpoints_failing CHECK ((consecutive_failures = 0) = (failing_since IS NULL))
);
CREATE INDEX webhook_endpoints_org_page_idx ON app.webhook_endpoints (org_id, created_at DESC, id DESC)
  WHERE org_id IS NOT NULL;
CREATE INDEX webhook_endpoints_owner_page_idx ON app.webhook_endpoints (owner_user_id, created_at DESC, id DESC)
  WHERE owner_user_id IS NOT NULL;
CREATE INDEX webhook_endpoints_created_by_idx ON app.webhook_endpoints (created_by);

ALTER TABLE app.webhook_endpoints ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.webhook_endpoints FORCE ROW LEVEL SECURITY;

CREATE TABLE app.webhook_deliveries (
  -- What the receiver reads as webhook-id, the same at every attempt and every redelivery.
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  endpoint_id     uuid NOT NULL REFERENCES app.webhook_endpoints (id) ON DELETE CASCADE,
  -- The endpoint's owner, copied by the trigger below, so that a policy checks each statement once, not each row.
  org_id          uuid,
  owner_user_id   uuid,
  event_name      text NOT NULL CHECK (length(event_name) BETWEEN 1 AND 60),
  -- The outbox event it came from, so that the same event handled twice makes one delivery (HOOK-04).
  source_event_id uuid NOT NULL,
  -- Signed and sent as it is, at every attempt.
  body            text NOT NULL CHECK (octet_length(body) <= 65536),
  status          text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'delivered', 'failed', 'mocked')),
  -- How many times it was sent again by hand: an earlier round of attempts does nothing after a later one.
  redeliveries    bigint  NOT NULL DEFAULT 0 CHECK (redeliveries >= 0),
  attempts        bigint  NOT NULL DEFAULT 0 CHECK (attempts >= 0),
  -- Of the last attempt. Of an endpoint's answer only the status is kept (HOOK-05).
  response_status bigint  CHECK (response_status BETWEEN 100 AND 999),
  failure         text CHECK (
                    failure IN ('timeout', 'unreachable', 'certificate', 'redirect', 'status', 'gone', 'paused',
                                'endpoint_off', 'sending_off')
                  ),
  duration_ms     bigint  CHECK (duration_ms >= 0),
  last_attempt_at timestamptz,
  created_at      timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT webhook_deliveries_single_tenant CHECK ((org_id IS NULL) <> (owner_user_id IS NULL)),
  CONSTRAINT webhook_deliveries_once UNIQUE (endpoint_id, source_event_id, event_name)
);
CREATE INDEX webhook_deliveries_page_idx ON app.webhook_deliveries (endpoint_id, created_at DESC, id DESC);
-- What the prune-webhook-deliveries job looks for.
CREATE INDEX webhook_deliveries_age_idx ON app.webhook_deliveries (created_at);

ALTER TABLE app.webhook_deliveries ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.webhook_deliveries FORCE ROW LEVEL SECURITY;

-- Runs as the role that inserts, so it reads only an endpoint that role may see: a request cannot file a delivery under
-- another owner's endpoint.
CREATE FUNCTION app.own_webhook_delivery() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
  SELECT e.org_id, e.owner_user_id INTO STRICT NEW.org_id, NEW.owner_user_id
  FROM app.webhook_endpoints e WHERE e.id = NEW.endpoint_id;
  RETURN NEW;
END
$$;
REVOKE EXECUTE ON FUNCTION app.own_webhook_delivery() FROM PUBLIC;
CREATE TRIGGER webhook_deliveries_owner BEFORE INSERT ON app.webhook_deliveries
  FOR EACH ROW EXECUTE FUNCTION app.own_webhook_delivery();

-- ---------------------------------------------------------------------------
-- Requests (app_api): their own tenant, checked once per statement. Whether a member may manage webhooks is decided
-- by the application (webhook:manage, an administrator's permission).
-- ---------------------------------------------------------------------------

GRANT SELECT, INSERT, DELETE ON app.webhook_endpoints TO app_api;
-- The owner and the creator are not among them: an endpoint cannot be moved to another tenant.
GRANT UPDATE (url, events, disabled_reason, disabled_at, consecutive_failures, failing_since, secret_version,
              previous_secret_until, revision, paused_until) ON app.webhook_endpoints TO app_api;
CREATE POLICY webhook_endpoints_api_select ON app.webhook_endpoints FOR SELECT TO app_api
  USING (
    CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL AND owner_user_id = (SELECT app.ctx_user_id())
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships membership
        WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
    END
  );
CREATE POLICY webhook_endpoints_api_insert ON app.webhook_endpoints FOR INSERT TO app_api
  WITH CHECK (
    created_by = (SELECT app.ctx_user_id()) AND CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL AND owner_user_id = (SELECT app.ctx_user_id())
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships membership
        WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
    END
  );
CREATE POLICY webhook_endpoints_api_update ON app.webhook_endpoints FOR UPDATE TO app_api
  USING (
    CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL AND owner_user_id = (SELECT app.ctx_user_id())
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships membership
        WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
    END
  )
  WITH CHECK (
    CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL AND owner_user_id = (SELECT app.ctx_user_id())
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships membership
        WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
    END
  );
CREATE POLICY webhook_endpoints_api_delete ON app.webhook_endpoints FOR DELETE TO app_api
  USING (
    CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL AND owner_user_id = (SELECT app.ctx_user_id())
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships membership
        WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
    END
  );

-- A request reads its deliveries, adds a test, and asks for one to be sent again. It deletes none: an endpoint's
-- deletion takes them, and the prune job takes the old ones.
GRANT SELECT, INSERT ON app.webhook_deliveries TO app_api;
GRANT UPDATE (status, redeliveries, response_status, failure, duration_ms) ON app.webhook_deliveries TO app_api;
CREATE POLICY webhook_deliveries_api_select ON app.webhook_deliveries FOR SELECT TO app_api
  USING (
    CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL AND owner_user_id = (SELECT app.ctx_user_id())
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships membership
        WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
    END
  );
CREATE POLICY webhook_deliveries_api_insert ON app.webhook_deliveries FOR INSERT TO app_api
  WITH CHECK (
    status = 'pending' AND redeliveries = 0 AND attempts = 0 AND CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL AND owner_user_id = (SELECT app.ctx_user_id())
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships membership
        WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
    END
  );
CREATE POLICY webhook_deliveries_api_update ON app.webhook_deliveries FOR UPDATE TO app_api
  USING (
    CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL AND owner_user_id = (SELECT app.ctx_user_id())
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships membership
        WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
    END
  )
  WITH CHECK (
    status = 'pending' AND CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL AND owner_user_id = (SELECT app.ctx_user_id())
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships membership
        WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
    END
  );

-- ---------------------------------------------------------------------------
-- System work (app_worker): fan-out, sending, the prune, and a deleted user's endpoints
-- ---------------------------------------------------------------------------

GRANT SELECT, DELETE ON app.webhook_endpoints TO app_worker;
GRANT UPDATE (disabled_reason, disabled_at, consecutive_failures, failing_since, paused_until)
  ON app.webhook_endpoints TO app_worker;
CREATE POLICY webhook_endpoints_worker_select ON app.webhook_endpoints FOR SELECT TO app_worker USING (true);
CREATE POLICY webhook_endpoints_worker_update ON app.webhook_endpoints FOR UPDATE TO app_worker
  USING (true) WITH CHECK (true);
CREATE POLICY webhook_endpoints_worker_delete ON app.webhook_endpoints FOR DELETE TO app_worker USING (true);

GRANT SELECT, INSERT, DELETE ON app.webhook_deliveries TO app_worker;
GRANT UPDATE (status, attempts, response_status, failure, duration_ms, last_attempt_at)
  ON app.webhook_deliveries TO app_worker;
CREATE POLICY webhook_deliveries_worker_select ON app.webhook_deliveries FOR SELECT TO app_worker USING (true);
CREATE POLICY webhook_deliveries_worker_insert ON app.webhook_deliveries FOR INSERT TO app_worker WITH CHECK (true);
CREATE POLICY webhook_deliveries_worker_update ON app.webhook_deliveries FOR UPDATE TO app_worker
  USING (true) WITH CHECK (true);
CREATE POLICY webhook_deliveries_worker_delete ON app.webhook_deliveries FOR DELETE TO app_worker USING (true);

-- The event a test or a redelivery records in a request. The fan-out records it too, as system work.
CREATE POLICY outgoing_webhooks_outbox_api_insert ON app.outbox FOR INSERT TO app_api
  WITH CHECK (
    (SELECT app.ctx_user_id()) IS NOT NULL AND status = 'pending' AND attempts = 0
    AND event_type IN ('outgoing_webhooks.delivery_due')
  );
