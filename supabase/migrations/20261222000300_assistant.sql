-- The assistant's conversations and their messages (AST-01, AST-07, AST-09).
--
-- A conversation belongs to the user who started it: nobody else reads it, an administrator of the organization
-- included, and one started in an organization is visible only while its user is a member. A message carries the
-- same user and organization as its conversation, which the composite foreign key enforces, so that each table's
-- policy reads its own columns only (tests/integration/test_policy_plans.py). The generated column scope stands for
-- the organization, a personal conversation included, so that the key is checked whether org_id is null or not.
-- Both tables go with their user's row, and an organization's with the organization.
--
-- A message of the assistant is 'running' while its run goes on, and at most one per conversation is (the partial
-- unique index), so that two sends cannot answer at once. A run whose server died leaves its message 'running'; the
-- application reports it as failed ('interrupted') once the longest a run may take has passed, and the next send
-- marks it so (app/modules/assistant).
--
-- MIG-02: expand. New tables, which the release before this one does not use, so that release keeps working while
-- this applies. Apply it before deploying the release that uses them.

CREATE TABLE app.assistant_conversations (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id     uuid NOT NULL REFERENCES app.users (id) ON DELETE CASCADE,
  org_id      uuid REFERENCES app.organizations (id) ON DELETE CASCADE,
  -- The first line of the first message; empty until there is one.
  title       text NOT NULL DEFAULT '' CHECK (length(title) <= 100),
  created_at  timestamptz NOT NULL,
  updated_at  timestamptz NOT NULL,
  scope       uuid NOT NULL GENERATED ALWAYS AS (COALESCE(org_id, '00000000-0000-0000-0000-000000000000'::uuid)) STORED,
  CONSTRAINT assistant_conversations_owner_key UNIQUE (id, user_id, scope)
);
CREATE INDEX assistant_conversations_personal_page_idx
  ON app.assistant_conversations (user_id, created_at DESC, id DESC) WHERE org_id IS NULL;
CREATE INDEX assistant_conversations_org_page_idx
  ON app.assistant_conversations (org_id, user_id, created_at DESC, id DESC) WHERE org_id IS NOT NULL;

CREATE TABLE app.assistant_messages (
  conversation_id     uuid NOT NULL,
  -- The user's message has the ID the client chose, so that sending it again starts nothing twice.
  id                  uuid NOT NULL,
  user_id             uuid NOT NULL,
  org_id              uuid,
  scope               uuid NOT NULL GENERATED ALWAYS AS (COALESCE(org_id, '00000000-0000-0000-0000-000000000000'::uuid)) STORED,
  position            bigint NOT NULL CHECK (position > 0),
  role                text NOT NULL CHECK (role IN ('user', 'assistant')),
  -- Text, tool calls and their results, in order (results cut to 2,000 characters).
  parts               jsonb NOT NULL CHECK (jsonb_typeof(parts) = 'array'),
  status              text NOT NULL CHECK (status IN ('complete', 'running', 'failed', 'cancelled')),
  error_code          text CHECK (error_code ~ '^[A-Za-z0-9_]{1,64}$'),
  input_tokens        bigint NOT NULL DEFAULT 0 CHECK (input_tokens >= 0),
  output_tokens       bigint NOT NULL DEFAULT 0 CHECK (output_tokens >= 0),
  cached_input_tokens bigint NOT NULL DEFAULT 0 CHECK (cached_input_tokens >= 0),
  created_at          timestamptz NOT NULL,
  completed_at        timestamptz,
  PRIMARY KEY (conversation_id, id),
  CONSTRAINT assistant_messages_position_key UNIQUE (conversation_id, position),
  CONSTRAINT assistant_messages_conversation_fk FOREIGN KEY (conversation_id, user_id, scope)
    REFERENCES app.assistant_conversations (id, user_id, scope) ON DELETE CASCADE
);
CREATE INDEX assistant_messages_conversation_idx ON app.assistant_messages (conversation_id, user_id, scope);
CREATE UNIQUE INDEX assistant_messages_one_running_idx ON app.assistant_messages (conversation_id)
  WHERE status = 'running';

ALTER TABLE app.assistant_conversations ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.assistant_conversations FORCE ROW LEVEL SECURITY;
ALTER TABLE app.assistant_messages ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.assistant_messages FORCE ROW LEVEL SECURITY;

-- Requests reach their own rows in their own context. A row of an organization needs a current membership of the
-- caller; the check compares with (SELECT app.ctx_org_id()), so it runs once per statement. One policy per command.
-- An update changes only the columns granted: who a row belongs to, and its place in the conversation, never change.
-- Nothing for the worker role: no webhook, job or event handler reads a conversation.
GRANT SELECT, INSERT, DELETE ON app.assistant_conversations TO app_api;
GRANT UPDATE (title, updated_at) ON app.assistant_conversations TO app_api;
GRANT SELECT, INSERT, DELETE ON app.assistant_messages TO app_api;
GRANT UPDATE (parts, status, error_code, input_tokens, output_tokens, cached_input_tokens, completed_at)
  ON app.assistant_messages TO app_api;

CREATE POLICY assistant_conversations_api_select ON app.assistant_conversations FOR SELECT TO app_api
  USING (
    user_id = (SELECT app.ctx_user_id()) AND CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships membership
        WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
    END
  );
CREATE POLICY assistant_conversations_api_insert ON app.assistant_conversations FOR INSERT TO app_api
  WITH CHECK (
    user_id = (SELECT app.ctx_user_id()) AND CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships membership
        WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
    END
  );
CREATE POLICY assistant_conversations_api_update ON app.assistant_conversations FOR UPDATE TO app_api
  USING (
    user_id = (SELECT app.ctx_user_id()) AND CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships membership
        WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
    END
  )
  WITH CHECK (
    user_id = (SELECT app.ctx_user_id()) AND CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships membership
        WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
    END
  );
CREATE POLICY assistant_conversations_api_delete ON app.assistant_conversations FOR DELETE TO app_api
  USING (
    user_id = (SELECT app.ctx_user_id()) AND CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships membership
        WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
    END
  );

CREATE POLICY assistant_messages_api_select ON app.assistant_messages FOR SELECT TO app_api
  USING (
    user_id = (SELECT app.ctx_user_id()) AND CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships membership
        WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
    END
  );
CREATE POLICY assistant_messages_api_insert ON app.assistant_messages FOR INSERT TO app_api
  WITH CHECK (
    user_id = (SELECT app.ctx_user_id()) AND CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships membership
        WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
    END
  );
CREATE POLICY assistant_messages_api_update ON app.assistant_messages FOR UPDATE TO app_api
  USING (
    user_id = (SELECT app.ctx_user_id()) AND CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships membership
        WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
    END
  )
  WITH CHECK (
    user_id = (SELECT app.ctx_user_id()) AND CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships membership
        WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
    END
  );
CREATE POLICY assistant_messages_api_delete ON app.assistant_messages FOR DELETE TO app_api
  USING (
    user_id = (SELECT app.ctx_user_id()) AND CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships membership
        WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
    END
  );
