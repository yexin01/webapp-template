-- Whether a user holds a membership, for the reconcile-memberships job (DEC-009, TEN-07).
--
-- The job re-verifies users with a stale membership, least recently tried or read first. Its index
-- (users_memberships_reconcile_idx) also held every user without a membership, and those come first: a user read
-- once who is in no organization, or who was removed from every organization, heads the index for good, and each
-- run walked past all of them before it found a stale membership. The next migrations fill in the flag and index
-- only the users who have it.
--
-- The writes of memberships keep it (identity/adapters/repository.py): a read of a user's memberships sets it to
-- whether the user then holds one, and a user's deletion clears it. A user without it holds no membership. An
-- organization's deletion can leave it set on a user it left with none, which is harmless (the job also needs a
-- stale membership): that user's next read clears it.
--
-- A migration of its own, so that its lock on app.users (brief: the constant default rewrites nothing) is released
-- before the next migrations' backfill and index builds.

ALTER TABLE app.users ADD COLUMN has_memberships boolean NOT NULL DEFAULT false;
