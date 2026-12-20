-- Billing (the Stripe integration): the Stripe customer each user is linked to, the
-- user's subscriptions, the ledger of Stripe's webhook events, and reconciliation
-- bookkeeping (BILL-19).
--
-- The tables follow the core schema's security model (20261014000001_core_schema.sql):
-- schema app, row-level security enabled and forced, requests (app_api) limited to the
-- caller's own rows, and system work (app_worker) to what it needs. The statements
-- before the reconciliation bookkeeping were written in the core schema; they moved
-- here unchanged and in the same order (D-005), so that the integration's migrations
-- are files of its own.

CREATE TABLE app.billing_customers (
  user_id            uuid PRIMARY KEY REFERENCES app.users (id) ON DELETE RESTRICT,
  stripe_customer_id text NOT NULL UNIQUE CHECK (stripe_customer_id LIKE 'cus\_%'),
  created_at         timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE app.subscriptions (
  stripe_subscription_id text PRIMARY KEY CHECK (stripe_subscription_id LIKE 'sub\_%'),
  user_id                uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
  stripe_customer_id     text NOT NULL REFERENCES app.billing_customers (stripe_customer_id) ON DELETE RESTRICT,
  status                 text NOT NULL CHECK (status IN (
                           'incomplete', 'incomplete_expired', 'trialing', 'active',
                           'past_due', 'canceled', 'unpaid', 'paused')),
  plan_key               text NOT NULL CHECK (plan_key IN ('pro_monthly', 'pro_yearly', 'unknown')),
  price_id               text,
  current_period_end     timestamptz,
  cancel_at_period_end   boolean NOT NULL DEFAULT false,
  cancel_at              timestamptz,
  ended_at               timestamptz,
  synced_at              timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX subscriptions_user_idx ON app.subscriptions (user_id);
CREATE INDEX subscriptions_customer_idx ON app.subscriptions (stripe_customer_id);

-- Webhook ledger. Full payloads are not stored (DEC-004).
CREATE TABLE app.billing_events (
  stripe_event_id    text PRIMARY KEY,
  event_type         text NOT NULL,
  stripe_customer_id text,
  event_created_at   timestamptz NOT NULL,
  received_at        timestamptz NOT NULL DEFAULT now(),
  processed_at       timestamptz,
  status             text NOT NULL CHECK (status IN ('received', 'processed', 'ignored', 'needs_reconciliation', 'failed')),
  attempts           integer NOT NULL DEFAULT 0
);
CREATE INDEX billing_events_status_idx ON app.billing_events (status) WHERE status <> 'processed';

-- ---------------------------------------------------------------------------
-- Row-level security
-- ---------------------------------------------------------------------------

ALTER TABLE app.billing_customers        ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.subscriptions            ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.billing_events           ENABLE ROW LEVEL SECURITY;

ALTER TABLE app.billing_customers        FORCE ROW LEVEL SECURITY;
ALTER TABLE app.subscriptions            FORCE ROW LEVEL SECURITY;
ALTER TABLE app.billing_events           FORCE ROW LEVEL SECURITY;

-- Requests read their own records and may create their own customer link.
GRANT SELECT, INSERT ON app.billing_customers TO app_api;
CREATE POLICY billing_customers_api_select ON app.billing_customers FOR SELECT TO app_api
  USING (user_id = app.ctx_user_id());
CREATE POLICY billing_customers_api_insert ON app.billing_customers FOR INSERT TO app_api
  WITH CHECK (user_id = app.ctx_user_id());

GRANT SELECT ON app.subscriptions TO app_api;
CREATE POLICY subscriptions_api_select ON app.subscriptions FOR SELECT TO app_api
  USING (user_id = app.ctx_user_id());

-- Worker role: Stripe webhooks, synchronization, and reconciliation.
GRANT SELECT, INSERT ON app.billing_customers TO app_worker;
GRANT SELECT, INSERT, UPDATE ON app.subscriptions TO app_worker;
GRANT SELECT, INSERT, UPDATE ON app.billing_events TO app_worker;

CREATE POLICY billing_customers_worker ON app.billing_customers FOR ALL TO app_worker USING (true) WITH CHECK (true);
CREATE POLICY subscriptions_worker ON app.subscriptions FOR ALL TO app_worker USING (true) WITH CHECK (true);
CREATE POLICY billing_events_worker ON app.billing_events FOR ALL TO app_worker USING (true) WITH CHECK (true);

-- ---------------------------------------------------------------------------
-- Reconciliation bookkeeping (BILL-19)
-- ---------------------------------------------------------------------------
--
-- The scheduled reconcile-billing job checks a bounded batch of customers per
-- run, least recently checked first, so a run stays within platform time limits
-- at any number of customers and every customer is still checked in turn.
-- Webhook events flagged as needing reconciliation are found by customer.

ALTER TABLE app.billing_customers ADD COLUMN reconciled_at timestamptz;
CREATE INDEX billing_customers_reconcile_idx ON app.billing_customers (reconciled_at NULLS FIRST, user_id);

CREATE INDEX billing_events_flagged_idx ON app.billing_events (stripe_customer_id)
  WHERE status = 'needs_reconciliation';

-- The worker may record when it checked a customer, and nothing else about it.
GRANT UPDATE (reconciled_at) ON app.billing_customers TO app_worker;
