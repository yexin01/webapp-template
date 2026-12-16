-- The deletion mark of a user (AUTH-07, decided by the owner on 2026-12-16).
--
-- Processing Clerk's user.deleted sets it, as the worker (identity/service.py), beside removing the user's
-- memberships. A token issued before the deletion verifies offline until it expires (a session token for about a
-- minute, an MCP access token for up to a day), so the mark is what refuses it: the context resolver answers 401 for
-- a marked user, and no membership event or membership read gives the user a row or a membership again. A user the
-- application never saw gets a row holding only the mark. The mark erases nothing: what the user left stays, and its
-- retention is the adopter's decision (DEC-004, ADR-0002).
--
-- Only the role that processes user.deleted may set it: the worker gains UPDATE on this column, beside the three
-- stamps it writes (20261212000100). Requests (app_api) hold no UPDATE or DELETE on app.users, so they can neither
-- mark a row nor clear a mark, and the condition added to their insert policy keeps them from creating their own row
-- already marked.
--
-- MIG-02: expand. It adds a nullable column, a column privilege and a condition on a policy; it drops, renames,
-- narrows, rewrites and revokes nothing. The release before it never names the column, and the rows it inserts leave
-- it null, so that release keeps working once this is applied: apply it before the deploy (the new release reads the
-- column). Until the new release runs, a user.deleted that the previous release processes removes the memberships
-- and sets no mark, and this migration marks no user deleted before it (finding them needs Clerk; no backfill is
-- built). Such a user's remaining tokens end as before, when they expire: a session token about a minute after it
-- was issued, an MCP access token at most a day after (MCP_ACCESS_TOKEN_MAX_LIFETIME_SECONDS).
--
-- It takes an ACCESS EXCLUSIVE lock on app.users, held until it commits: adding a column without a default rewrites
-- nothing, so it is a few milliseconds of work, but a long transaction on the table makes it wait, up to the runner's
-- lock_timeout, and every request waits behind it (each one reads its user). Run it again if it gives up.

ALTER TABLE app.users ADD COLUMN deleted_at timestamptz;

GRANT UPDATE (deleted_at) ON app.users TO app_worker;

ALTER POLICY users_api_insert ON app.users
  WITH CHECK (clerk_user_id = app.ctx_clerk_user_id() AND deleted_at IS NULL);
