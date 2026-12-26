-- The audit log can be read (the `audit` pack, AUD-01 to AUD-03). Until now the request role could only add to it.
--
-- One policy decides what a request reads, as the API's routes also decide it (DB-02):
--   * in a personal context, the user's own entries that name no organization;
--   * in an organization context, that organization's entries, and only while the user is one of its administrators.
-- The membership is looked up here, in the database, so a context that named another organization, or a role the user
-- no longer has, reads nothing. Every app.ctx_*() call and the membership check run once per statement, as InitPlans
-- (tests/integration/test_policy_plans.py). The policy does not let the request role change or delete an entry.
--
-- MIG-02: expand. A grant, a policy and an index: the release before this one keeps working while they apply. The
-- index build blocks writes to the audit log: seconds at a million rows. IF NOT EXISTS lets an operator build it by
-- hand first, with CREATE INDEX CONCURRENTLY and the same definition (.squawk.toml); the runner refuses this migration
-- while such a build has left the index INVALID. An organization's pages use audit_log_org_idx (the core schema).

GRANT SELECT ON app.audit_log TO app_api;

CREATE POLICY audit_api_select ON app.audit_log FOR SELECT TO app_api
  USING (
    CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL AND actor_user_id = (SELECT app.ctx_user_id())
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships m
        WHERE m.org_id = (SELECT app.ctx_org_id()) AND m.user_id = (SELECT app.ctx_user_id()) AND m.role = 'admin')
    END
  );

CREATE INDEX IF NOT EXISTS audit_log_personal_page_idx
  ON app.audit_log (actor_user_id, occurred_at DESC, id DESC)
  WHERE org_id IS NULL;
