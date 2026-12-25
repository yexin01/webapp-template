-- The rules of the feature flags (FLAG-02 to FLAG-04): which flags are on for everyone, a share of users, one
-- organization or one user.
--
-- A rule names a key a module declares and one subject: a user, an organization, or everyone when it names neither.
-- One rule for a key and a subject. Everyone's rule, and no other, has a share: the percent of users it admits while it
-- is on. Only the operator's command changes a rule (`python -m app.cli flags`, as the worker); a request reads
-- everyone's rules, the caller's own and those of the organization of its context, and writes none. A user's or an
-- organization's rules go when they are deleted: the triggers below run when identity marks either deleted, as it
-- removes no row, and the foreign keys when an operator removes one.
--
-- MIG-02: expand. A new table, and triggers on app.users and app.organizations that act on that table only, so the
-- release before this one keeps working while this applies. Apply it before deploying the release that uses it. The
-- triggers take a lock on each of the two tables while they are created, held until the migration commits.

CREATE TABLE app.feature_flag_rules (
  id      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  key     text NOT NULL CHECK (length(key) BETWEEN 3 AND 80),
  org_id  uuid REFERENCES app.organizations (id) ON DELETE CASCADE,
  user_id uuid REFERENCES app.users (id) ON DELETE CASCADE,
  enabled boolean NOT NULL,
  share   bigint CHECK (share BETWEEN 0 AND 100),
  set_at  timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT feature_flag_rules_one_subject CHECK (org_id IS NULL OR user_id IS NULL),
  CONSTRAINT feature_flag_rules_share_for_everyone CHECK ((share IS NOT NULL) = (org_id IS NULL AND user_id IS NULL)),
  CONSTRAINT feature_flag_rules_one_per_subject UNIQUE NULLS NOT DISTINCT (key, org_id, user_id)
);
CREATE INDEX feature_flag_rules_org_idx ON app.feature_flag_rules (org_id) WHERE org_id IS NOT NULL;
CREATE INDEX feature_flag_rules_user_idx ON app.feature_flag_rules (user_id) WHERE user_id IS NOT NULL;
CREATE INDEX feature_flag_rules_everyone_idx ON app.feature_flag_rules (key) WHERE org_id IS NULL AND user_id IS NULL;

ALTER TABLE app.feature_flag_rules ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.feature_flag_rules FORCE ROW LEVEL SECURITY;

-- Requests: read only. The membership is checked once per statement (tests/integration/test_policy_plans.py).
GRANT SELECT ON app.feature_flag_rules TO app_api;
CREATE POLICY feature_flag_rules_api_select ON app.feature_flag_rules FOR SELECT TO app_api
  USING (
    (SELECT app.ctx_user_id()) IS NOT NULL AND (
      (org_id IS NULL AND user_id IS NULL)
      OR user_id = (SELECT app.ctx_user_id())
      OR (org_id = (SELECT app.ctx_org_id()) AND EXISTS (
            SELECT 1 FROM app.organization_memberships m
            WHERE m.org_id = (SELECT app.ctx_org_id()) AND m.user_id = (SELECT app.ctx_user_id())))
    )
  );

-- The worker: the command, which reads every rule and changes them.
GRANT SELECT, INSERT, UPDATE, DELETE ON app.feature_flag_rules TO app_worker;
CREATE POLICY feature_flag_rules_worker ON app.feature_flag_rules FOR ALL TO app_worker USING (true) WITH CHECK (true);

-- A deleted user's or organization's rules go (FLAG-04). The worker, which marks them, runs these.
CREATE FUNCTION app.feature_flag_rules_of_a_deleted_user() RETURNS trigger LANGUAGE plpgsql SET search_path = '' AS $$
BEGIN
  DELETE FROM app.feature_flag_rules WHERE user_id = NEW.id;
  RETURN NULL;
END
$$;
REVOKE ALL ON FUNCTION app.feature_flag_rules_of_a_deleted_user() FROM PUBLIC;
CREATE TRIGGER feature_flag_rules_of_a_deleted_user AFTER UPDATE OF deleted_at ON app.users
  FOR EACH ROW WHEN (OLD.deleted_at IS NULL AND NEW.deleted_at IS NOT NULL)
  EXECUTE FUNCTION app.feature_flag_rules_of_a_deleted_user();

CREATE FUNCTION app.feature_flag_rules_of_a_deleted_organization() RETURNS trigger
  LANGUAGE plpgsql SET search_path = '' AS $$
BEGIN
  DELETE FROM app.feature_flag_rules WHERE org_id = NEW.id;
  RETURN NULL;
END
$$;
REVOKE ALL ON FUNCTION app.feature_flag_rules_of_a_deleted_organization() FROM PUBLIC;
CREATE TRIGGER feature_flag_rules_of_a_deleted_organization AFTER UPDATE OF deleted_at ON app.organizations
  FOR EACH ROW WHEN (OLD.deleted_at IS NULL AND NEW.deleted_at IS NOT NULL)
  EXECUTE FUNCTION app.feature_flag_rules_of_a_deleted_organization();
