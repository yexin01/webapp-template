-- The projects policies check the membership once per statement, not once for every row a statement reads.
--
-- The policies of 20261030000012 compared the membership with the row (m.org_id = projects.org_id) and called
-- app.ctx_*() bare. PostgreSQL ran that EXISTS as a correlated SubPlan for each row: an unpaged count over one
-- organization of a million rows took about 6 s, where the form below takes about 0.4 s. A row passes the
-- organization branch only if its org_id equals the context's organization, so the membership checked can be the
-- context's instead of the row's. The EXISTS then names no column of the row, and with every app.ctx_*() call
-- wrapped in (SELECT ...), each runs once per statement, as an InitPlan.
--
-- Who may read, create, change, or delete which rows is unchanged: each policy admits exactly the rows it admitted
-- before. tests/integration/test_policy_plans.py refuses a policy subquery that runs per row, on every table.

ALTER POLICY projects_api_select ON app.projects
  USING (
    CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL AND owner_user_id = (SELECT app.ctx_user_id())
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships m
        WHERE m.org_id = (SELECT app.ctx_org_id()) AND m.user_id = (SELECT app.ctx_user_id()))
    END
  );

ALTER POLICY projects_api_insert ON app.projects
  WITH CHECK (
    created_by = (SELECT app.ctx_user_id()) AND CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL AND owner_user_id = (SELECT app.ctx_user_id())
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships m
        WHERE m.org_id = (SELECT app.ctx_org_id()) AND m.user_id = (SELECT app.ctx_user_id()))
    END
  );

ALTER POLICY projects_api_update ON app.projects
  USING (
    CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL AND owner_user_id = (SELECT app.ctx_user_id())
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships m
        WHERE m.org_id = (SELECT app.ctx_org_id()) AND m.user_id = (SELECT app.ctx_user_id()))
    END
  )
  WITH CHECK (
    CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL AND owner_user_id = (SELECT app.ctx_user_id())
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships m
        WHERE m.org_id = (SELECT app.ctx_org_id()) AND m.user_id = (SELECT app.ctx_user_id()))
    END
  );

ALTER POLICY projects_api_delete ON app.projects
  USING (
    CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL AND owner_user_id = (SELECT app.ctx_user_id())
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships m
        WHERE m.org_id = (SELECT app.ctx_org_id()) AND m.user_id = (SELECT app.ctx_user_id()))
    END
  );
