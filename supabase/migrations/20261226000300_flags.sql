-- pack flags: what operators override of the flags that the modules declare in code (FLAG-02 to FLAG-04).
--
-- A row is the rule of one flag, by its key; a flag with no row answers its declared default. The flags themselves are
-- code, so a row whose key no module declares any more says nothing to anyone, and an operator sees it, to delete it.
-- users and organizations name the internal IDs that get the flag whatever the percentage. They reference no table on
-- purpose: the application looks nothing up about them when they are stored, so storing one says nothing about whether
-- it exists. A deleted user is taken out of them by a handler of identity.user_deleted.
--
-- Only the worker reads and writes: an evaluation, which runs on a connection of its own so that a failed read leaves
-- the request's transaction as it was, and the operator routes, after their policy. A request's role has no grant, so
-- no request can read who is targeted or change a flag, whatever it runs.
--
-- MIG-02: expand. A new table, which the release before this one does not use, so that release keeps working while
-- this applies. Apply it before deploying the release that uses it: until then every flag answers its default, and
-- each read logs flag_read_failed.

CREATE TABLE app.flag_overrides (
  key           text PRIMARY KEY CHECK (length(key) <= 81 AND key ~ '^[a-z][a-z0-9_]{0,39}\.[a-z][a-z0-9_]{0,39}$'),
  -- On or off for everyone; NULL: nothing is said.
  everyone      boolean,
  percentage    bigint CHECK (percentage BETWEEN 0 AND 100),
  users         uuid[] NOT NULL DEFAULT '{}' CHECK (cardinality(users) <= 1000),
  organizations uuid[] NOT NULL DEFAULT '{}' CHECK (cardinality(organizations) <= 1000),
  -- When the rule last changed.
  changed_at    timestamptz NOT NULL,
  -- A new one at every change: a write names the one it replaces, so that two operators do not undo each other.
  revision      uuid NOT NULL DEFAULT gen_random_uuid()
);

ALTER TABLE app.flag_overrides ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.flag_overrides FORCE ROW LEVEL SECURITY;

GRANT SELECT, INSERT, UPDATE, DELETE ON app.flag_overrides TO app_worker;
CREATE POLICY flag_overrides_worker ON app.flag_overrides FOR ALL TO app_worker USING (true) WITH CHECK (true);
