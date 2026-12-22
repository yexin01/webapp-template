-- pack llm: the tokens each user's calls used, for the day's budgets and for the user to see (LLM-15).
--
-- llm_usage holds one row per day (UTC), user, organization, feature, provider and model; llm_usage_days one row per
-- day with everyone's tokens, so that the budget for everyone reads one row. Counts and names only: no prompt, answer
-- or text of any kind.
--
-- The worker writes both, after each call. A user reads their own rows, in every organization, and never the day's
-- total, which is a number about everyone. A user's rows go with the user. An organization that is removed leaves its
-- members' counts, without the organization: ``detached`` keeps such a row apart from the one of the same day that the
-- user has outside any organization, which the unique constraint would otherwise refuse to let it become.
--
-- The prune-llm-usage job deletes what is older than 400 days.
--
-- MIG-02: expand. Two new tables, which the release before this one does not use. Apply it before deploying the
-- release that uses it: until then a call to a model or an embedding fails, since the budget cannot be read.

CREATE TABLE app.llm_usage (
  id                  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  day                 date NOT NULL,
  user_id             uuid NOT NULL REFERENCES app.users (id) ON DELETE CASCADE,
  org_id              uuid REFERENCES app.organizations (id) ON DELETE SET NULL,
  detached            bigint NOT NULL DEFAULT 0,
  feature             text NOT NULL CHECK (length(feature) BETWEEN 1 AND 64),
  provider            text NOT NULL CHECK (length(provider) BETWEEN 1 AND 40),
  model               text NOT NULL CHECK (length(model) BETWEEN 1 AND 200),
  requests            bigint NOT NULL CHECK (requests >= 0),
  input_tokens        bigint NOT NULL CHECK (input_tokens >= 0),
  cached_input_tokens bigint NOT NULL CHECK (cached_input_tokens >= 0),
  output_tokens       bigint NOT NULL CHECK (output_tokens >= 0),
  CONSTRAINT llm_usage_one_row UNIQUE NULLS NOT DISTINCT (day, user_id, org_id, feature, provider, model, detached)
);
-- For the deletion of a user or an organization; the unique constraint serves the reads, which start with the day.
CREATE INDEX llm_usage_user_idx ON app.llm_usage (user_id);
CREATE INDEX llm_usage_org_idx ON app.llm_usage (org_id) WHERE org_id IS NOT NULL;

CREATE TABLE app.llm_usage_days (
  day    date PRIMARY KEY,
  tokens bigint NOT NULL CHECK (tokens >= 0)
);

-- When the organization is cleared (the foreign key's ON DELETE SET NULL), the row takes its own id in ``detached``.
CREATE FUNCTION app.llm_usage_detach() RETURNS trigger LANGUAGE plpgsql SET search_path = '' AS $$
BEGIN
  NEW.detached := NEW.id;
  RETURN NEW;
END
$$;
REVOKE ALL ON FUNCTION app.llm_usage_detach() FROM PUBLIC;
CREATE TRIGGER llm_usage_detach BEFORE UPDATE OF org_id ON app.llm_usage
  FOR EACH ROW WHEN (OLD.org_id IS NOT NULL AND NEW.org_id IS NULL) EXECUTE FUNCTION app.llm_usage_detach();

ALTER TABLE app.llm_usage ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.llm_usage FORCE ROW LEVEL SECURITY;
ALTER TABLE app.llm_usage_days ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.llm_usage_days FORCE ROW LEVEL SECURITY;

-- Requests read their user's rows, and write nothing.
GRANT SELECT ON app.llm_usage TO app_api;
CREATE POLICY llm_usage_api_select ON app.llm_usage FOR SELECT TO app_api USING (user_id = (SELECT app.ctx_user_id()));

-- The worker adds to the counts and prunes them. It never changes who or what a row is about.
GRANT SELECT, INSERT, DELETE, UPDATE (requests, input_tokens, cached_input_tokens, output_tokens)
  ON app.llm_usage TO app_worker;
CREATE POLICY llm_usage_worker_select ON app.llm_usage FOR SELECT TO app_worker USING (true);
CREATE POLICY llm_usage_worker_insert ON app.llm_usage FOR INSERT TO app_worker WITH CHECK (true);
CREATE POLICY llm_usage_worker_update ON app.llm_usage FOR UPDATE TO app_worker USING (true) WITH CHECK (true);
CREATE POLICY llm_usage_worker_delete ON app.llm_usage FOR DELETE TO app_worker USING (true);

GRANT SELECT, INSERT, DELETE, UPDATE (tokens) ON app.llm_usage_days TO app_worker;
CREATE POLICY llm_usage_days_worker_select ON app.llm_usage_days FOR SELECT TO app_worker USING (true);
CREATE POLICY llm_usage_days_worker_insert ON app.llm_usage_days FOR INSERT TO app_worker WITH CHECK (true);
CREATE POLICY llm_usage_days_worker_update ON app.llm_usage_days FOR UPDATE TO app_worker
  USING (true) WITH CHECK (true);
CREATE POLICY llm_usage_days_worker_delete ON app.llm_usage_days FOR DELETE TO app_worker USING (true);
