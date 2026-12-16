-- The reconcile-memberships job reads none of the users who hold no membership (DEC-009, TEN-07).
--
-- Indexes, in the job's order, only the users who hold a membership (20261207000120 flagged them). The job's
-- statement (list_users_with_stale_memberships) requires the flag, so it walks this index and none of the users who
-- hold no membership (tests/integration/test_membership_reconcile.py).
--
-- The index on the memberships' verified_at serves a run when nothing is stale: it finds that in a few index
-- entries instead of reading every membership.
--
-- Each build blocks writes to its table while it runs: seconds at a million rows. IF NOT EXISTS lets an operator
-- build either index by hand first, with CREATE INDEX CONCURRENTLY and the same definition (.squawk.toml); the
-- runner refuses this migration while such a build has left the index INVALID.
--
-- users_memberships_reconcile_idx stays: the previous release's statement walks it until the code that ships with
-- these migrations is deployed. Dropping it is this change's contract step (MIG-02), for a later release.

CREATE INDEX IF NOT EXISTS users_memberships_reconcile_live_idx
  ON app.users ((GREATEST(memberships_checked_at, memberships_verified_at)), id)
  WHERE has_memberships;

CREATE INDEX IF NOT EXISTS organization_memberships_verified_idx
  ON app.organization_memberships (verified_at, user_id);
