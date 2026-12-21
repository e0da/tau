# Model 0025: Outside-In Durable Resolver & Signal-Join Core

Executable Quint specification for outside-in durable resolution over a journaled data plane (`#675`).

## Files

- [`spec.qnt`](spec.qnt) — Core state machine (`durable_resolver`) modeling:
  - Node states: `Pending`, `Waiting`, `Ready`, `Resolved`, `Failed`
  - Signal-join fan-in dependencies (`root -> {verify, leaf_a}`, `verify -> {review, leaf_b}`, `review -> {leaf_a}`)
  - Bounded recurrence (`review -> fixup -> re-verify`) with `MAX_RECURRENCE = 2`
  - Eager vs. lazy outside-in scheduling
  - Crash/restart recovery and duplicate wake/replay idempotency
- [`spec_defects.qnt`](spec_defects.qnt) — Five seeded-defect counterexamples paired with mitigated steps and anti-deadlock progress witnesses (`durable_resolver_defects`).

## Verification

```bash
quint typecheck models/0025_durable_resolver/spec.qnt
quint typecheck models/0025_durable_resolver/spec_defects.qnt
quint run --backend=rust --seed=0x25 --max-samples=2000 --max-steps=40 \
  --invariant=inv_all models/0025_durable_resolver/spec.qnt
```

See also [docs/models/0025-durable-resolver.md](../../docs/models/0025-durable-resolver.md) and [py/tests/test_durable_resolver_model.py](../../py/tests/test_durable_resolver_model.py).
