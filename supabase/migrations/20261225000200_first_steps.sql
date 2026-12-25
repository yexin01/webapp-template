-- That a user put their list of first steps away, in their personal context or in one organization (STEP-04).
--
-- Nothing about a step is stored: whether one is done is asked of the module that declares it at every read
-- (app/modules/first_steps). A row here means that the list is away; deleting it shows the list again.
--
-- A user reads, writes and deletes their own rows only, those of the transaction's context: the personal one when
-- it names no organization, else that organization's while they are its member. Nothing is updated, and the worker
-- needs nothing. Each policy is the form of the module template: CASE on the context, and every app.ctx_*() call in
-- (SELECT ...), so each runs once per statement (tests/integration/test_policy_plans.py).
--
-- A deleted user or organization is first only marked (deleted_at); these rows go when it is erased, as every row
-- that names it does (ON DELETE CASCADE, docs/data-inventory.md).
--
-- MIG-02: expand. A new table, which the release before this one does not use, so that release keeps working while
-- this applies. Apply it before deploying the release that uses it.

CREATE TABLE app.first_steps_dismissals (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id      uuid NOT NULL REFERENCES app.users (id) ON DELETE CASCADE,
  -- NULL for the personal context.
  org_id       uuid REFERENCES app.organizations (id) ON DELETE CASCADE,
  dismissed_at timestamptz NOT NULL DEFAULT now(),
  -- One for a user and a context. NULLS NOT DISTINCT: the personal context holds one too.
  CONSTRAINT first_steps_dismissals_one_per_context UNIQUE NULLS NOT DISTINCT (user_id, org_id)
);
-- The unique index leads with user_id and serves every statement and the cascade from users; this one serves the
-- cascade from organizations.
CREATE INDEX first_steps_dismissals_org_idx ON app.first_steps_dismissals (org_id) WHERE org_id IS NOT NULL;

ALTER TABLE app.first_steps_dismissals ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.first_steps_dismissals FORCE ROW LEVEL SECURITY;

GRANT SELECT, INSERT, DELETE ON app.first_steps_dismissals TO app_api;
CREATE POLICY first_steps_dismissals_api_select ON app.first_steps_dismissals FOR SELECT TO app_api
  USING (
    user_id = (SELECT app.ctx_user_id()) AND CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships membership
        WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
    END
  );
CREATE POLICY first_steps_dismissals_api_insert ON app.first_steps_dismissals FOR INSERT TO app_api
  WITH CHECK (
    user_id = (SELECT app.ctx_user_id()) AND CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships membership
        WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
    END
  );
CREATE POLICY first_steps_dismissals_api_delete ON app.first_steps_dismissals FOR DELETE TO app_api
  USING (
    user_id = (SELECT app.ctx_user_id()) AND CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships membership
        WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
    END
  );
