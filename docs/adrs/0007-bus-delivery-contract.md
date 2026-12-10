---
id: adr-0007
kind: adr
status: accepted
title: Bus Delivery, Retention, Lease, and State-Event Contract
applies_to: repo
depends_on:
  - adr-0006
  - model-0007-bus
---

# ADR-0007: Bus Delivery, Retention, Lease, and State-Event Contract

## Decision

The NATS JetStream bus (`tau/adapters/bus/nats.py`, ADR-0006) enforces six concrete operational contracts. Each invariant below cites the test(s) that enforce it against a real local JetStream hub+leaf cluster:

1. **At-least-once delivery with idempotent handlers:**
   - Subscriber-side dedupe (`bus_seen` KV) makes duplicate delivery rare, but callers must treat delivery as **at-least-once** and keep handlers idempotent.
   - Lease heartbeat renewal (`_heartbeat`), commit (`_deliver_and_commit`), and rollback (`_rollback_claimed`) all compare-and-set on the claim's KV revision; if another drainer reclaims the lease after a stall, the stale drainer stops renewing, does not overwrite the new claim, and omits the lost message from `fetch`/`drain`'s return value.
   - Enforced by `py/tests/test_bus_reliability.py`: `test_b1_concurrent_fetches_on_overlapping_topics_deliver_at_most_once`, `test_b1_stalled_heartbeat_does_not_overwrite_reclaimed_lease`, `test_b1_commit_and_rollback_cas_do_not_overwrite_reclaimed_lease`.

2. **Bounded `bus_seen` TTL (no purge-on-ack):**
   - `bus_seen` keys are never purged on ack because overlapping topic subscriptions (e.g. `room.d` and `room.*`) require the seen entry to deduplicate the second copy.
   - Instead, `bus_seen` is bounded by a 7-day KV TTL (`SEEN_TTL_S = 7 * 24 * 3600`), bounding storage to `publish_rate * 7d`.
   - Enforced by `py/tests/test_bus_conformance_model.py`: `test_stream_retention_limits_enforced_on_leaf_and_hub`, `test_publish_and_ack_past_max_msgs_offline_headroom_and_no_double_delivery`, `test_overlapping_subscriptions_concurrent_fetch_never_double_delivers`.

3. **Backpressure on full leaf streams (`BusError` + caller retry):**
   - `HUB_STREAM` (`BUS`) uses `RetentionPolicy.INTEREST`; leaf streams (`BUS_<domain>`) use `RetentionPolicy.LIMITS` with `DiscardPolicy.NEW` and positive `max_msgs`/`max_bytes` bounds.
   - When a leaf stream is full and cannot reclaim sourced messages, `publish()` raises `BusError` rather than silently dropping messages; callers retry with backoff as live drainers reclaim space.
   - Enforced by `py/tests/test_bus_conformance_model.py`: `test_retention_invariant_positive_bounds`, `test_apply_retention_enforces_discard_new_on_existing_leaf_stream`, `test_three_by_forty_cycles_and_offline_thirty_after_reclaim`, `test_three_hundred_message_burst_delivers_all`.

4. **Hub-proven, incarnation-scoped leaf reclaim (zero wall clocks):**
   - Leaf streams are purged only up to a sequence positively proven to have been sourced onto `HUB_STREAM` (never derived from `src.lag`), persisted in `bus_leaf_acked` KV keyed with `leaf_info.created.isoformat()` so empty `INTEREST` hubs remember.
   - `publish()` stamps a `Tau-Leaf-Created` header with `leaf_info.created.isoformat()`, and both `fetch()` and `_confirmed_leaf_seq()` require exact header equality—never comparing hub and leaf wall clocks—so a recreated leaf (wiped, reinstalled, or `leave_domain` + rejoin) resets its confirmed sequence without purging unsourced messages even under arbitrary clock skew.
   - Enforced by `py/tests/test_bus_conformance_model.py`: `test_reclaim_sourced_leaf_never_purges_concurrent_publish`, `test_recreate_leaf_never_purges_unsourced_messages`, `test_recreate_leaf_clock_skew_never_purges_unsourced_messages`, `test_fetch_ignores_stale_leaf_incarnation_header`.

5. **Serialized hub-stream config writes with CAS lease and local monotonic deadline:**
   - Leaf registration (`_ensure_hub`) and deregistration (`leave_domain`) are additive against a CAS-updated `bus_sources` KV registry, serialized by a lease on key `hub-sources-lock` in the `bus_sources_lock` KV bucket, renewed via CAS.
   - `check_alive()` enforces both the CAS renewal state and a local monotonic deadline (`last_renewal + ttl - margin`), so a holder whose event loop stalls past its TTL aborts before mutating `HUB_STREAM`.
   - Enforced by `py/tests/test_bus_conformance_model.py`: `test_ensure_cas_concurrent_leaves_leave_domain_and_lease_renewal`.

6. **Crash-safe state events from an incremental watermark:**
   - `bus.state.update` writes `{"by", "value"}` to `bus_state` KV with CAS and bounded retries; the KV revision is the event's identity (`state.<key>.<rev>`).
   - `bus.inbox.drain` and `bus.inbox.watch` incrementally reconcile `KV_bus_state` from a CAS-advanced `bus_state_meta/watermark` through the `Bus` port's `state_revisions_since` and watermark methods (one ordered consumer, `DeliverPolicy.BY_START_SEQUENCE`, in the NATS driver), recovering any event lost in a crash between `kv.put` and publish without per-key history scans or duplicate republishing.
   - Enforced by `py/tests/test_bus_state_crash_model.py`: `test_set_state_crash_window_recovers_via_watch_and_drain_and_bounds_retries`, `test_state_reconcile_watermark_scales_and_does_not_republish`; the port methods by `BusConformance` (`py/tau/testing/conformance/bus.py`) against NATS and `FakeBus`.
