---
id: model-0021-capability-lifecycle
kind: model
status: active
title: Formal Model of Capability Lifecycle and Fault Containment
applies_to: repo
depends_on:
  - guide-model-to-ship
evidence:
  - models/capability_lifecycle/capability_lifecycle.qnt
  - models/capability_lifecycle/capability_lifecycle_defects.qnt
  - py/tests/test_capability_lifecycle_model.py
---

# Formal Model of Capability Lifecycle and Fault Containment

Executable Quint model of the end-to-end async capability lifecycle: low-friction pubsub capability requests, clustering and triage, lease-backed builder claims, full-fidelity release pipeline, per-overlay pin adoption, revocation, and lossy/reordered bus notifications backed by canonical state queries.

- **Model:** [capability_lifecycle.qnt](../../models/capability_lifecycle/capability_lifecycle.qnt)
- **Fault-containment proofs:** [capability_lifecycle_defects.qnt](../../models/capability_lifecycle/capability_lifecycle_defects.qnt)
- **Test suite:** [test_capability_lifecycle_model.py](../../py/tests/test_capability_lifecycle_model.py)

## Scope & State Space

- **Requests (`requests`):** Sessions submit async requests (`requested`) with subscribing sessions. Triage resolves each request to `declined` (with a non-empty `decline_reason`), `deduped` (merged into an existing accepted cluster `C`, transferring all subscribers to `C`), or `accepted` (creating cluster `C`).
- **Clusters (`clusters`):** Accepted clusters progress through lease-backed claims (`claimed` with bounded `lease_until` tick; expires on `tick` if claimant crashes so another healthy builder can reclaim) -> `built` -> `ci_verified` -> `reviewed` (branching into `changes_requested` -> `built` rework, `closed_unmerged` terminal, or `merged` -> `released` -> optionally `revoked`), plus `abandoned` terminal for dropped accepted clusters.
- **Per-Overlay Pin Adoption (`overlay_pin`):** Each overlay (`overlay_a`, `overlay_b`) maintains an independent pin version. Sessions in overlay `O` may invoke capability `c` only when `c` is `released`, `release_version <= overlay_pin[O]`, and not `revoked`.
- **Bus Notifications (`bus_queue`, `obs_rank`):** Models at-least-once, lossy, and reordered delivery. Bus messages are hints while canonical state is truth; consumers maintain a monotonic high-water milestone rank so stale/reordered messages never regress observed state and `poll_canonical_state` recovers from drops.

## Invariants

1. `inv_no_build_without_triage` — No capability enters `claimed`, `built`, `ci_verified`, `reviewed`, `changes_requested`, `closed_unmerged`, `merged`, `released`, or `revoked` unless its cluster was `accepted` in triage.
2. `inv_single_claimant` — At most one active (unexpired) claimant per cluster; no zombie claim blocks progress after lease expiry.
3. `inv_invoke_only_pinned_not_revoked` — Every recorded invocation by overlay `O` targets a version that is `released`, `<= overlay_pin[O]`, and not `revoked` (and never `closed_unmerged` or unreviewed).
4. `inv_notify_monotonic_and_honest` — Subscriber observed milestone rank never decreases, never observes `released` before actual release, deduped subscribers are transferred to the target cluster, and `declined` requests carry a non-empty reason.

## Simulation & 3-Part Fault-Containment Proofs

Simulated via `quint run --backend=rust` (status: `simulated`):

```bash
quint run --backend=rust --seed=0x21 --max-samples=2000 --max-steps=30 \
  --invariant=inv_all models/capability_lifecycle/capability_lifecycle.qnt
```

Each of the 6 anticipated faults is checked across three executable checks in [test_capability_lifecycle_model.py](../../py/tests/test_capability_lifecycle_model.py):

1. **Unguarded fault breaks invariant:** `--step=<defect_action> --invariant=<broken_invariant>` reports `[violation]`.
2. **Routing guard contains fault:** `--step=<mitigated_action> --invariant=<broken_invariant>` reports `[ok]`.
3. **Anti-deadlock progress witness:** `--step=<mitigated_action> --invariant=<progress_witness>` reports `[violation]`, demonstrating the guarded system still reaches useful completed progress rather than deadlocking.

| Failure Mode | Fault | Broken Invariant | Routing Guard |
| :--- | :--- | :--- | :--- |
| `claimant_crash` | Builder crashes holding claim | `inv_single_claimant` | Lease expiry + reclaim |
| `duplicate_requests` | Two sessions submit overlapping requests | `inv_notify_monotonic_and_honest` | Triage cluster dedup + subscriber transfer |
| `bus_loss_and_reorder` | Bus drops or reorders milestone notifications | `inv_notify_monotonic_and_honest` | Consumer monotonic high-water filter + canonical state query |
| `review_rejection` | PR rejected at review or changes requested | `inv_invoke_only_pinned_not_revoked` | `closed_unmerged` terminal + rework loop gating `released` |
| `overlay_pin_lag` | New capability released while overlay still on older pin | `inv_invoke_only_pinned_not_revoked` | Overlay pin check before invocation |
| `revert_after_release` | Released capability reverted | `inv_invoke_only_pinned_not_revoked` | `revoked` transition + subscriber notice + invoke exclusion |
