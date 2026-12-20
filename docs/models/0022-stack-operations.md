---
id: model-0022-stack-operations
kind: model
status: active
title: Formal Model of Stack Operations and Single-Stack Integrator Guard
applies_to: repo
depends_on:
  - guide-model-to-ship
evidence:
  - models/stack_operations/stack_operations.qnt
  - models/stack_operations/stack_operations_defects.qnt
  - py/tests/test_stack_operations_model.py
---

# Formal Model of Stack Operations and Single-Stack Integrator Guard

Executable Quint model of stacked PR operations, single-integrator push ownership, single-active-stack enforcement with explicit reasoned exemptions, sound merge-point selection, and local-only sync after a downstack PR merges into `main`.

- **Model:** [stack_operations.qnt](../../models/stack_operations/stack_operations.qnt)
- **Fault-containment proofs:** [stack_operations_defects.qnt](../../models/stack_operations/stack_operations_defects.qnt)
- **Test suite:** [test_stack_operations_model.py](../../py/tests/test_stack_operations_model.py)

## Invariants

1. `inv_single_active_stack` — At most one active `base=main` stack exists unless an explicit reasoned exemption is recorded.
2. `inv_only_integrator_pushes_shared` — Builders only commit to isolated local branches; only the single repo integrator pushes shared stack branches or opens PRs.
3. `inv_no_push_after_downstack_merge` — After a downstack PR merges into `main`, upstack branches do not force-push as a reaction; local sync only.
4. `inv_merge_point_sound` — The selected merge point is always the highest PR in the stack whose entire downstack is green, approved, and shippable.

## Simulation & 3-Part Fault-Containment Proofs

Simulated via `quint run --backend=rust` (status: `simulated`):

```bash
quint run --backend=rust --seed=0x22 --max-samples=2000 --max-steps=30 \
  --invariant=inv_all models/stack_operations/stack_operations.qnt
```

| Failure Mode | Fault | Broken Invariant | Routing Guard |
| :--- | :--- | :--- | :--- |
| `parallel_main_pr` | Opening a second `base=main` PR without an exemption | `inv_single_active_stack` | Single-stack guard requiring stacking onto active top or explicit exemption |
| `builder_direct_push` | Builder pushes directly to a shared stack branch | `inv_only_integrator_pushes_shared` | Builder-local commits only; single integrator owns shared pushes |
| `premature_push_after_merge` | Force-pushing upstack branch after downstack merge | `inv_no_push_after_downstack_merge` | Local-only sync after GitHub retargets upstack PR |
| `stale_merge_point` | Selecting an upstack PR across an unapproved middle PR | `inv_merge_point_sound` | Full-downstack shippability check for merge-point selection |
