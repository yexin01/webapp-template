-- What a user was told inside the app, and the kinds of it they turned off (NTF-01 to NTF-06).
--
-- The worker writes a notification: the module that sends one runs in an outbox handler or a job, and its adapter
-- (app/modules/notifications) checks in the same transaction that the user is not deleted, has not turned the kind
-- off and, for a notice about an organization, is its member. A user reads their own and marks them read: that is all
-- a request may do to them. A notice about an organization is shown only while its user is a member of it, by the
-- memberships as the database holds them.
--
-- The same key for the same user is one notification, so that a handler that runs twice tells them once. created_at
-- is set by the application under a lock on the user, later than every one that user already has: "mark all as read"
-- marks up to the newest one the reader saw, and whatever was written after they looked is newer than it.
--
-- MIG-02: expand. New tables, which the release before this one does not use, so that release keeps working while
-- this applies. Apply it before deploying the release that uses them.

CREATE TABLE app.notifications (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id    uuid NOT NULL REFERENCES app.users (id) ON DELETE CASCADE,
  -- The organization it is about; NULL when it is about the user alone.
  org_id     uuid REFERENCES app.organizations (id) ON DELETE CASCADE,
  kind       text NOT NULL CHECK (length(kind) BETWEEN 3 AND 81),
  title      text NOT NULL CHECK (length(title) BETWEEN 1 AND 120),
  body       text NOT NULL DEFAULT '' CHECK (length(body) <= 500),
  -- A path of this application: one "/" first, never two or "/\", which a browser reads as another host.
  link       text CHECK (length(link) <= 500 AND link ~ '^/($|[^/\\])'),
  key        text NOT NULL CHECK (length(key) BETWEEN 1 AND 200),
  created_at timestamptz NOT NULL,
  read_at    timestamptz,
  CONSTRAINT notifications_one_per_key UNIQUE (user_id, key)
);
-- A user's list, newest first, and the newest one they have.
CREATE INDEX notifications_page_idx ON app.notifications (user_id, created_at DESC, id DESC);
-- The unread count, and what "mark all as read" changes: most rows are read, and are not in it.
CREATE INDEX notifications_unread_idx ON app.notifications (user_id, created_at DESC) WHERE read_at IS NULL;
CREATE INDEX notifications_org_idx ON app.notifications (org_id) WHERE org_id IS NOT NULL;
-- The prune reads the oldest rows first.
CREATE INDEX notifications_age_idx ON app.notifications (created_at);

-- A row is a kind the user turned off; no row, and the kind is on.
CREATE TABLE app.notification_preferences (
  user_id uuid NOT NULL REFERENCES app.users (id) ON DELETE CASCADE,
  kind    text NOT NULL CHECK (length(kind) BETWEEN 3 AND 81),
  PRIMARY KEY (user_id, kind)
);

ALTER TABLE app.notifications ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.notifications FORCE ROW LEVEL SECURITY;
ALTER TABLE app.notification_preferences ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.notification_preferences FORCE ROW LEVEL SECURITY;

-- Requests: their own rows, in any context. The organizations are read once per statement, into an array, and not
-- once for every row (tests/integration/test_policy_plans.py). Of a notification only read_at can change.
GRANT SELECT, UPDATE (read_at) ON app.notifications TO app_api;
CREATE POLICY notifications_api_select ON app.notifications FOR SELECT TO app_api
  USING (
    user_id = (SELECT app.ctx_user_id()) AND (org_id IS NULL OR org_id = ANY (ARRAY(
      SELECT membership.org_id FROM app.organization_memberships membership
      WHERE membership.user_id = (SELECT app.ctx_user_id()))))
  );
CREATE POLICY notifications_api_update ON app.notifications FOR UPDATE TO app_api
  USING (
    user_id = (SELECT app.ctx_user_id()) AND (org_id IS NULL OR org_id = ANY (ARRAY(
      SELECT membership.org_id FROM app.organization_memberships membership
      WHERE membership.user_id = (SELECT app.ctx_user_id()))))
  )
  WITH CHECK (user_id = (SELECT app.ctx_user_id()));

GRANT SELECT, INSERT, DELETE ON app.notification_preferences TO app_api;
CREATE POLICY notification_preferences_api ON app.notification_preferences FOR ALL TO app_api
  USING (user_id = (SELECT app.ctx_user_id()))
  WITH CHECK (user_id = (SELECT app.ctx_user_id()));

-- The worker: it writes notices and, in prune-notifications, deletes old ones. It reads what those two need, and
-- never what a notice says.
GRANT INSERT, SELECT (id, user_id, key, created_at, read_at), DELETE ON app.notifications TO app_worker;
CREATE POLICY notifications_worker ON app.notifications FOR ALL TO app_worker USING (true) WITH CHECK (true);

GRANT SELECT ON app.notification_preferences TO app_worker;
CREATE POLICY notification_preferences_worker ON app.notification_preferences FOR SELECT TO app_worker USING (true);
