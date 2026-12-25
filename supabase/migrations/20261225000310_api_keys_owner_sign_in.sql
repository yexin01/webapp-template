-- Whether Clerk lets a user sign in, as the API last read it (KEY-05, design §16). A session ends with Clerk's session,
-- within about a minute, when the user is banned, locked or deprovisioned; an API key has no session, so a request with
-- one reads the user from Clerk and keeps the answer here no longer than the staleness bound of memberships (DEC-009).
--
-- sign_in_checked_at is when that read started (NULL: never read, or a user.updated event asked for a new one), and
-- sign_in_barred what it said: banned, locked, deprovisioned, or unknown to Clerk. The worker writes both, as it writes
-- the memberships' stamps (identity/adapters/repository.py); requests (app_api) hold no UPDATE on app.users.
--
-- MIG-02: expand. A column with a constant default and a nullable one, and a column privilege; the release before this
-- one names neither, so it keeps working while this applies. Apply it before the deploy of the release that reads them.
--
-- A migration of its own, so that its lock on app.users, which lasts only a moment (neither column rewrites the table),
-- is released at once. It waits for long transactions on the table up to the runner's lock_timeout: run it again if it
-- gives up.

ALTER TABLE app.users ADD COLUMN sign_in_barred boolean NOT NULL DEFAULT false;
ALTER TABLE app.users ADD COLUMN sign_in_checked_at timestamptz;

GRANT UPDATE (sign_in_barred, sign_in_checked_at) ON app.users TO app_worker;
