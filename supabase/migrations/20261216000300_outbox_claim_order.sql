-- The outbox claims first attempts before retries (ARCH-15; decided by the owner on 2026-12-16).
--
-- A drain leases due events one at a time (claim_outbox in apps/api/app/kernel/infrastructure/store.py): first the
-- events no worker has tried yet, then the retries, each kind in the order it fell due (ORDER BY attempts > 0,
-- available_at, id). No retry, not even one of an event that keeps killing its worker, then holds back a first attempt;
-- among the retries the due time still decides. This index has that order, so a claim reads the first due event of a
-- backlog instead of sorting every due event, and one that finds nothing due stops at the first event not yet due
-- (tests/integration/test_outbox_claim_order.py).
--
-- MIG-02: additive. It drops, renames and rewrites nothing, so it is not a destructive change, and it needs no expand
-- step before it. outbox_due_idx stays: the previous release's claim (ORDER BY available_at, id) reads it, so that
-- release keeps working while this migration applies and after. This release's claim does not read it: dropping it in a
-- later release, once no instance of the previous one runs, would be this change's contract step (MIG-02).
--
-- The build blocks writes to app.outbox while it runs, so a request that records an event waits for it. It reads the
-- whole table, processed events included, though it indexes only the pending ones: 0.2 to 0.4 s for a million rows
-- on a local PostgreSQL 17.11 (measured on 2026-12-16), longer from a cold cache or a slower disk. IF NOT EXISTS lets
-- an operator build the index by hand first, with CREATE INDEX CONCURRENTLY and the same definition (.squawk.toml);
-- the runner refuses this migration while such a build has left the index INVALID.

CREATE INDEX IF NOT EXISTS outbox_claim_order_idx
  ON app.outbox ((attempts > 0), available_at, id)
  WHERE status = 'pending';
