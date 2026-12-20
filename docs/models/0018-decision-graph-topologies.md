---
id: model-0018-decision-graph-topologies
kind: model
status: active
title: Formal Model of Advanced Decision Graph Topologies
applies_to: repo
depends_on:
  - guide-model-to-ship
  - model-0016-decision-graph
  - model-0017-decision-graph-execution
evidence:
  - docs/models/decision-graph-topologies/decision_graph_topologies.qnt
  - docs/models/decision-graph-topologies/decision_graph_topologies_defects.qnt
  - py/tests/test_decision_graph_topologies_model.py
---

# Formal Model of Advanced Decision Graph Topologies

Level 2 Quint model for `e0da/tau#601` (Stage 2: safety invariants of all 4 advanced decision-graph topologies: asymmetric two-sided deferral, router-to-specialist DAG, confirm-before-escalate diamond, and two-level PR top-k aggregator).

- **Model:** [decision_graph_topologies.qnt](decision-graph-topologies/decision_graph_topologies.qnt)
- **Seeded defects:** [decision_graph_topologies_defects.qnt](decision-graph-topologies/decision_graph_topologies_defects.qnt)

## Scope & State Space

- **Asymmetric two-sided deferral (`deferral_checks`):** Models threshold bands `0 <= tau_low <= tau_high <= 100` and widened bands `[tau_low_wide, tau_high_wide]` over scores in `[0, 100]`. Scores in `[tau_low, tau_high]` always yield `abstain` -> `next_tier` or `human` (never silently `pass`), and widening the band preserves monotonic risk-coverage.
- **Router-to-specialist DAG (`router_checks`):** Models a router selecting from statically declared specialist subgraphs (`security`, `perf`, `style`) or returning `abstain`, which falls back to the conservative union of all declared specialists.
- **Confirm-before-escalate diamond (`confirm_checks`):** Models a 3-leaf cheap-then-verify diamond where the verifier is invoked strictly on leaves triggered by the cheap stage (`verifier_states[i] == skipped` on clear leaves) and any verifier `abstain` degrades to `human`.
- **Two-level PR top-k aggregator (`pr_topk_checks`):** Models PR file inspection under budget `k` (`1..4`) over `1..6` total files. Confirmed `high`/`fail` files within budget always fail the PR; any uninspected overflow above budget escalates explicitly (`abstain` -> `human`) rather than silently marking the PR clean.

## Transitions

| Action | Guards & Effects |
| --- | --- |
| `check_asymmetric_deferral` | Evaluates narrow and widened `[tau_low, tau_high]` bands against a score, escalating deferred scores to `next_tier` or `human`. |
| `check_router_specialist` | Routes to a declared specialist subgraph or falls back to the full union on router `abstain`. |
| `check_confirm_before_escalate` | Runs cheap stage on 3 leaves, invokes verifier only on triggered leaves, and escalates verifier `abstain` to `human`. |
| `check_pr_topk_aggregator` | Aggregates inspected files up to budget `k`, failing on any confirmed `high`/`fail` and escalating any uninspected overflow to `human`. |

## Invariants

1. `inv_asymmetric_deferral_safe` — `0 <= tau_low_wide <= tau_low <= tau_high <= tau_high_wide <= 100`; scores in `[tau_low, tau_high]` always yield `abstain` -> `next_tier`/`human` (never silently `pass`); widening `[tau_low, tau_high]` monotonically preserves deferral and never creates new auto-decisions.
2. `inv_router_specialist_safe` — Router only selects statically declared specialist subgraphs; when the router returns `abstain`, execution falls back to the conservative union/full subgraph (never silently skips risk checks).
3. `inv_confirm_before_escalate_faithful` — Verifier is invoked only on leaves triggered by the cheap stage (zero wasted verifier calls on clear leaves); verifier `abstain` degrades to `human` (never silently clears a triggered risk).
4. `inv_pr_topk_aggregator_safe` — Never drops a confirmed `high`/`fail` file below budget `k`; any uninspected overflow above budget escalates explicitly (`abstain` -> `human`) rather than silently marking the PR clean.

## Verification & Seeded-Defect Counterexamples

### Bounded Model-Checking Proof (Apalache)

```bash
quint verify --max-steps=5 --invariant=inv_all \
  docs/models/decision-graph-topologies/decision_graph_topologies.qnt
```

- **Checker:** Apalache `0.62.4` (`build: 7954daf`), `VCGen produced 11 verification condition(s)`.
- **Depth:** `--max-steps=5`.
- **Result:** `The outcome is: NoError` — `[ok] No violation found (6124ms)`.

### Simulation & Seeded-Defect Counterexamples

```bash
quint run --max-samples=2000 --max-steps=20 --invariant=inv_all \
  docs/models/decision-graph-topologies/decision_graph_topologies.qnt
```

Result: `[ok] No violation found (94ms at 21277 traces/second)` across 2,000 traces (max 20 steps).

Every topology invariant is proven load-bearing via concrete counterexamples in `decision_graph_topologies_defects.qnt` (verified with both Apalache `quint verify` and `quint run`):

| Seeded Defect Action | Violated Invariant | Result |
| --- | --- | --- |
| `step_defect_deferral_silent_pass` | `inv_asymmetric_deferral_safe` | `[violation] Found an issue` |
| `step_defect_router_abstain_skips` | `inv_router_specialist_safe` | `[violation] Found an issue` |
| `step_defect_confirm_wasted_or_silent_clear` | `inv_confirm_before_escalate_faithful` | `[violation] Found an issue` |
| `step_defect_pr_topk_silent_overflow` | `inv_pr_topk_aggregator_safe` | `[violation] Found an issue` |
