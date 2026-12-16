-- Flags the users who already hold a membership (DEC-009, TEN-07). From now on the writes of memberships keep the
-- flag of 20261207000110 (identity/adapters/repository.py).
--
-- The UPDATE runs as app_worker, the role that writes the flag at runtime. Row-level security is forced on both
-- tables, so a migration role that is neither a superuser nor BYPASSRLS reads their rows only through the runtime
-- roles' policies: migration 1 makes the role that runs it a member of app_worker, whose policies let every row
-- through. A migration role that cannot act as app_worker gets an error here, where the UPDATE alone would flag
-- nobody, silently, and be recorded as applied.
--
-- A migration of its own. It holds each member's row until it commits, and a write of a member that comes meanwhile
-- (a membership read, a membership webhook, the job) waits for that row while it holds a lock on app.users. A table
-- lock this transaction asked for after the UPDATE, as an index build does, would then wait for that write: a
-- deadlock. The next migration builds the indexes (tests/integration/test_membership_reconcile.py).
--
-- The code that keeps the flag ships with this migration: apply the migrations first, then deploy. A first
-- membership that the previous code writes in between leaves its user without the flag, so the job skips that user
-- until the user's next read.

SET LOCAL ROLE app_worker;

UPDATE app.users u SET has_memberships = true
WHERE NOT u.has_memberships
  AND EXISTS (SELECT 1 FROM app.organization_memberships m WHERE m.user_id = u.id);

RESET ROLE;
