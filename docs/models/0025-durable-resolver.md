---
id: model-0025-durable-resolver
kind: model
status: active
title: Formal Model of the Outside-In Durable Resolver and Signal-Join Core
applies_to: repo
depends_on:
  - guide-model-to-ship
evidence:
  - models/0025_durable_resolver/spec.qnt
  - models/0025_durable_resolver/spec_defects.qnt
  - py/tests/test_durable_resolver_model.py
  - py/tests/test_durable_resolver.py
---

# Formal Model of the Outside-In Durable Resolver and Signal-Join Core

Executable Quint model of outside-in durable resolution over a journaled data plane, modeling Pull/Push signal-join duality, bounded recurrence loops (`review -> fixup -> re-verify`), eager vs. lazy scheduling, and crash/restart replay idempotency.

- **Model:** [spec.qnt](../../models/0025_durable_resolver/spec.qnt)
- **Fault-containment proofs:** [spec_defects.qnt](../../models/0025_durable_resolver/spec_defects.qnt)
- **Model test suite:** [test_durable_resolver_model.py](../../py/tests/test_durable_resolver_model.py)
- **Pure domain implementation:** [durable_resolver.py](../../py/tau/domain/durable_resolver.py)

## Scope & State Space

- **Node Lifecycle:** Every node transitions through `Pending`, `Waiting`, `Ready`, `Resolved`, and `Failed`.
- **Signal-Join Fan-In:** `root` joins on `{verify, leaf_a}`, `verify` joins on `{review, leaf_b}`, and `review` depends on `{leaf_a}`. A waiting node promotes to `Ready` only when all required dependencies are durably `Resolved` in the journal.
- **Bounded Recurrence:** `review` may request `fixup -> re-verify` up to `MAX_RECURRENCE` times, incrementing node epochs so downstream joins re-verify against the new epoch. Exhausting the bound transitions `review` to `Failed` rather than looping infinitely.
- **Eager vs. Lazy Scheduling:** In `lazy` mode, only nodes in the transitive demand closure may leave `Pending`. In `eager` mode, `Pending` nodes may be activated proactively.
- **Journal-Only Durability & Replay Idempotency:** Every `Resolved` transition persists a durable journal record first. Crash/restart reconstructs state solely from the journal, and duplicate wakes or signal replays emit zero duplicate effects.

## Invariants

1. `inv_bounded_recurrence` — `0 <= recurrence_count <= MAX_RECURRENCE`.
2. `inv_join_soundness` — Every `Ready` or `Resolved` node has all dependencies durably `Resolved` in the journal.
3. `inv_journal_before_resolved` — Every `Resolved` node has a matching durable `Resolved` entry in the journal.
4. `inv_lazy_demand_only` — In `lazy` mode, no node outside `demanded` leaves `Pending`.
5. `inv_replay_idempotency` — Duplicate signal replays and restarts produce zero duplicate effects.

## Simulation & 3-Part Fault-Containment Proofs

Simulated via `quint run --backend=rust` (status: `simulated`):

```bash
quint run --backend=rust --seed=0x25 --max-samples=2000 --max-steps=40 \
  --invariant=inv_all models/0025_durable_resolver/spec.qnt
```

| Failure Mode | Fault | Broken Invariant | Routing Guard |
| :--- | :--- | :--- | :--- |
| `unbounded_recurrence` | Rework loop fires after reaching `MAX_RECURRENCE` | `inv_bounded_recurrence` | Recurrence guard caps rework at `MAX_RECURRENCE` and fails cleanly when exhausted |
| `premature_join_fire` | Join promotes `root` to `Ready` before all dependencies are durably resolved | `inv_join_soundness` | Join predicate requires `all_deps_resolved(nodes, journal, n)` |
| `ephemeral_resolve_without_journal` | Node marked `Resolved` without persisting durable signal to journal | `inv_journal_before_resolved` | Resolution appends durable journal entry before state commit |
| `lazy_unrequested_work` | Undemanded node activated in `lazy` mode | `inv_lazy_demand_only` | Eager activation guarded by `mode == "eager"` |
| `duplicate_replay_effect` | Replaying an already-journaled signal emits a duplicate side effect | `inv_replay_idempotency` | Idempotent replay filter skips already-journaled signal keys |
