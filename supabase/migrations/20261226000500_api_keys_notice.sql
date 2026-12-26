-- A new key tells its owner (KEY-12): the request that makes a key records the event, and the worker, which reads the
-- key again by its ID, sends the notice (app/modules/api_keys, ApiKeyService.tell_created).
--
-- MIG-02: additive. It adds one policy, and the release before this one records no such event, so that release keeps
-- working while this applies. Apply it before deploying the release that uses it, whose new keys the outbox would
-- refuse without it.
CREATE POLICY api_keys_outbox_api_insert ON app.outbox FOR INSERT TO app_api
  WITH CHECK (
    (SELECT app.ctx_user_id()) IS NOT NULL AND status = 'pending' AND attempts = 0
    AND event_type IN ('api_keys.created')
  );
