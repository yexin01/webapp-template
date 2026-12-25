-- The prune deletes read notifications made more than 90 days ago (NTF-06). Unread ones stay a year, and through the
-- index on created_at alone the read ones are reached only past every unread one of the same age: a batch then costs
-- as much as that backlog, and with enough of it outlasts its statement timeout, so that nothing is deleted again.
-- This index holds the read ones only, oldest first.
--
-- MIG-02: expand. An index: the release before this one keeps working while it applies. The build blocks writes to the
-- table: seconds at a million rows. IF NOT EXISTS lets an operator build it by hand first, with CREATE INDEX
-- CONCURRENTLY and the same definition (.squawk.toml); the runner refuses this migration while such a build has left
-- the index INVALID.

CREATE INDEX IF NOT EXISTS notifications_read_age_idx
  ON app.notifications (created_at)
  WHERE read_at IS NOT NULL;
