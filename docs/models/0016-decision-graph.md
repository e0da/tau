---
id: model-0016-decision-graph
kind: model
status: active
title: Formal Model of Decision Graph Composition Algebra
applies_to: repo
depends_on:
  - guide-model-to-ship
  - model-0015-multimodal-parallel-ladder
evidence:
  - docs/models/decision-graph/decision_graph.qnt
  - docs/models/decision-graph/decision_graph_defects.qnt
  - py/tests/test_decision_graph_model.py
---

# Formal Model of Decision Graph Composition Algebra

Level 2 Quint model for `e0da/tau#601` (3-valued `pass | fail | abstain` decision-composition algebra, `#598`-grounded System One leaf metadata, all 7 combinators, all 8 laws, and both worked examples: `tau pr ready` and `risk` decomposition).

- **Model:** [decision_graph.qnt](decision-graph/decision_graph.qnt)
- **Seeded defects:** [decision_graph_defects.qnt](decision-graph/decision_graph_defects.qnt)

## Scope & State Space

- **Leaves (`leaf_evals`):** Models `system_one`, `deterministic`, `heuristic`, and `human` leaves returning 3-valued verdicts (`pass | fail | abstain`) with separate `#598`-grounded `confidence` (concentration, NOT `P(correct)`) and `max_prob` (`max(probabilities)` for Brier/ECE) fields, per-question `min_confidence`, and `cost`.
- **Order invariance (`order_checks`):** Verifies that permuting inputs to `all`, `any`, and `k-of-n` preserves the exact 3-valued verdict.
- **Short-circuiting `sequence` (`sequence_checks`):** Verifies that left-to-right short-circuiting on `fail` yields the exact same verdict as full `all` evaluation with `seq_cost <= full_cost`.
- **Monotonicity (`monotonicity_checks`):** Verifies that moving any input toward `pass` (`fail (0) < abstain (1) < pass (2)`) never moves `all`, `any`, or `k-of-n` toward `fail`.
- **`k-of-n` endpoints (`kofn_endpoint_checks`):** Verifies `k-of-n(n, xs) == all(xs)` and `k-of-n(1, xs) == any(xs)`.
- **Selective-functor `branch` (`branch_checks`):** Verifies that every selected target belongs to the statically declared `declared_nodes` set and terminates within `MAX_DEPTH`.
- **Per-item `map` (`map_checks`):** Verifies independent item evaluation reduced by `all`, `any`, or `k-of-n`.
- **Human-terminated `fallback` (`fallback_checks`):** Verifies `abstain` escalation through secondary resolvers ending in a `human` terminal (`pass | fail`).
- **Worked example 1 (`pr_ready_evals`):** Models `tau pr ready` as a 5-condition `all` sign-off (`ci_green`, `approved`, `no_unresolved_threads`, `carried_approval_patch_id`, `not_draft`).
- **Worked example 2 (`risk_evals`):** Models `risk` decomposition as 5 atomic `noul` leaves (`touches_accounting`, `touches_auth`, `touches_data_migration`, `touches_public_api`, `missing_tests`) combined deterministically with `fallback` to `human_review`.

## Transitions

| Action | Guards & Effects |
| --- | --- |
| `eval_leaf` | Evaluates a `system_one`, `deterministic`, `heuristic`, or `human` leaf with `#598` metadata; `system_one` abstains when `confidence < min_confidence`, and `human` always resolves `pass \| fail`. |
| `check_order_invariance` | Evaluates `all`, `any`, and `k-of-n` on a verdict vector and a cyclic permutation of it. |
| `check_sequence` | Evaluates `sequence` short-circuiting on `fail` against full `all` evaluation and tracks `seq_cost <= full_cost`. |
| `check_monotonicity` | Advances one condition in `[v0, v1, v2]` toward `pass` and checks `all`, `any`, and `k-of-n`. |
| `check_kofn_endpoints` | Evaluates `k-of-n` at `k = n` and `k = 1` alongside `all` and `any`. |
| `check_branch` | Dispatches to a statically declared node within `MAX_DEPTH`. |
| `check_map` | Reduces per-item verdicts using `all`, `any`, or `k-of-n`. |
| `check_fallback` | Escalates `abstain` from `primary` to `secondary` to `human_verdict` (`pass \| fail`). |
| `eval_pr_ready` | Evaluates the 5-condition `tau pr ready` `all` sign-off. |
| `eval_risk_decomposition` | Evaluates the 5 atomic `noul` risk leaves, deterministic combiner, and `fallback` to `human_review`. |

## Invariants

1. `inv_leaf_metadata` — Leaves carry valid kinds, 3-valued verdicts, bounded `confidence`/`max_prob`/`min_confidence`, `system_one` abstention below `min_confidence`, and non-abstaining `human` leaves.
2. `inv_law1_order_invariance` — Verdict does not depend on order within `all`, `any`, and `k-of-n` (order affects cost only).
3. `inv_law2_sequence_short_circuit` — `sequence` short-circuit equals full `all` evaluation verdict, with `seq_cost <= full_cost`.
4. `inv_law3_fail_dominates_all` — `fail` dominates in `all`.
5. `inv_law4_all_abstain_never_passes` — `all` with no `fail` and `>= 1` `abstain` yields `abstain`, never `pass`.
6. `inv_law5_monotonicity` — Moving a condition toward `pass` never moves sign-off toward `fail`.
7. `inv_law6_k_of_n_endpoints` — `k-of-n` with `k = n` equals `all`, and with `k = 1` equals `any`.
8. `inv_law7_termination` — Every path terminates in a `pass`/`fail` decision or a `human` terminal within `MAX_DEPTH`.
9. `inv_law8_branch_static_targets` — `branch` reaches only nodes declared up front in `declared_nodes`.
10. `inv_map_soundness` — `map` applies the declared reducer (`all`, `any`, `k_of_n`) faithfully.
11. `inv_worked_examples` — Both `tau pr ready` and `risk` decomposition obey the algebra and human fallback semantics.

## Verification & Seeded-Defect Counterexamples

### Bounded Model-Checking Proof (Apalache)

```bash
quint verify --max-steps=5 --invariant=inv_all \
  docs/models/decision-graph/decision_graph.qnt
```

- **Checker:** Apalache `0.62.4` (`build: 7954daf`), `VCGen produced 38 verification condition(s)`.
- **Depth:** `--max-steps=5`.
- **Result:** `The outcome is: NoError` — `[ok] No violation found (13634ms)`.

### Simulation & Seeded-Defect Counterexamples

```bash
quint run --max-samples=2000 --max-steps=20 --invariant=inv_all \
  docs/models/decision-graph/decision_graph.qnt
```

Result: `[ok] No violation found (87ms at 22989 traces/second)` across 2,000 traces (max 20 steps).

Every law is proven load-bearing via concrete counterexamples in `decision_graph_defects.qnt`:

| Seeded Defect Action | Violated Invariant | Result |
| --- | --- | --- |
| `step_defect_order_dependent` | `inv_law1_order_invariance` | `[violation] Found an issue` |
| `step_defect_sequence_mismatch` | `inv_law2_sequence_short_circuit` | `[violation] Found an issue` |
| `step_defect_all_ignores_fail` | `inv_law3_fail_dominates_all` | `[violation] Found an issue` |
| `step_defect_all_abstain_passes` | `inv_law4_all_abstain_never_passes` | `[violation] Found an issue` |
| `step_defect_non_monotonic` | `inv_law5_monotonicity` | `[violation] Found an issue` |
| `step_defect_kofn_endpoint_mismatch` | `inv_law6_k_of_n_endpoints` | `[violation] Found an issue` |
| `step_defect_non_terminating_fallback` | `inv_law7_termination` | `[violation] Found an issue` |
| `step_defect_branch_undeclared_target` | `inv_law8_branch_static_targets` | `[violation] Found an issue` |
