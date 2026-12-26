-- The notice of a new key (KEY-12, the `api-keys` pack). The request that makes a key records the event
-- api_keys.key_created in its transaction (ApiKeyService.create), and the notice follows from it. As for every event a
-- request records, the outbox's policy for the request role names it.
CREATE POLICY api_keys_outbox_api_insert ON app.outbox FOR INSERT TO app_api
  WITH CHECK (
    (SELECT app.ctx_user_id()) IS NOT NULL AND status = 'pending' AND attempts = 0
    AND event_type IN ('api_keys.key_created')
  );
