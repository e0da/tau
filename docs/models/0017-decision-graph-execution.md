---
id: model-0017-decision-graph-execution
kind: model
status: active
title: Formal Model of Decision Graph Execution Semantics
applies_to: repo
depends_on:
  - guide-model-to-ship
  - model-0016-decision-graph
evidence:
  - docs/models/decision-graph-execution/decision_graph_execution.qnt
  - docs/models/decision-graph-execution/decision_graph_execution_defects.qnt
  - py/tests/test_decision_graph_execution_model.py
---

# Formal Model of Decision Graph Execution Semantics

Level 2 Quint model for `e0da/tau#601` (Stage 2: general DAG execution with shared-node memoization, trace soundness, short-circuit/lazy evaluation with explicit `skipped` markers, budget/timeout exhaustion degrading to `abstain` -> `human`, and shadow execution isolation).

- **Model:** [decision_graph_execution.qnt](decision-graph-execution/decision_graph_execution.qnt)
- **Seeded defects:** [decision_graph_execution_defects.qnt](decision-graph-execution/decision_graph_execution_defects.qnt)

## Scope & State Space

- **DAG acyclicity & cycle refusal (`dag_checks`):** Models 4-node directed graphs with both valid DAGs and cyclic graphs (self-loops, 2-cycles, 3-cycles). Valid DAGs are accepted and terminate; cyclic graphs are refused (`accepted == false`, `terminated == false`).
- **Shared-node memoization (`memo_checks`):** Models a diamond DAG (`root = all(left, right)` where `left = any(shared, a)` and `right = any(shared, b)`), comparing memoized evaluation (`shared_eval_count == 1`) against unmemoized tree evaluation (`memo_root_verdict == tree_root_verdict`).
- **Execution trace soundness (`trace_checks`):** Verifies that every recorded parent verdict in the execution trace equals its combinator (`all`, `any`, `sequence`) applied to its children's verdicts.
- **Short-circuit & lazy faithfulness (`lazy_checks`):** Verifies `sequence` stops at the first `fail`, `fallback` only runs secondary on `abstain`, `branch` only evaluates the chosen arm, and every unexecuted node is explicitly marked `skipped` (never silently `pass` or `fail`).
- **Budget / timeout safety (`budget_checks`):** Verifies that exhausting step/cost budget mid-execution degrades to `abstain` -> `human` (`pass | fail`), never silently defaulting to `pass`.
- **Shadow isolation (`shadow_checks`):** Verifies that shadow execution never mutates the primary verdict or side effects, and records every disagreement along with its shadow trace.

## Transitions

| Action | Guards & Effects |
| --- | --- |
| `check_dag` | Evaluates valid DAGs and cyclic graphs; refuses cycles and executes acyclic graphs to termination. |
| `check_memoization` | Evaluates a diamond DAG with memoized shared node vs. unmemoized tree evaluation. |
| `check_trace` | Records a parent verdict for `all`, `any`, or `sequence` over 3 child verdicts. |
| `check_lazy` | Evaluates `sequence`, `fallback`, or `branch` with explicit `skipped` states for unexecuted nodes. |
| `check_budget` | Runs a 3-step graph against a finite budget, degrading to `abstain` -> `human` on exhaustion. |
| `check_shadow` | Runs a shadow graph alongside primary without mutating primary verdict or side effects, recording disagreements and shadow traces. |

## Invariants

1. `inv_dag_acyclic` — Every valid graph is acyclic and terminates; cyclic graphs are refused.
2. `inv_memoization_faithful` — Evaluating a shared node once and reusing its cached verdict produces the exact same root verdict as unmemoized tree evaluation.
3. `inv_trace_sound` — Every parent verdict in the execution trace equals its combinator applied to its children's verdicts.
4. `inv_short_circuit_lazy` — `sequence` never evaluates past the first `fail`; `fallback` never runs secondary unless primary returned `abstain`; `branch` only evaluates the chosen arm; unexecuted nodes are explicitly marked `skipped`.
5. `inv_budget_safe` — Exhausting step/cost budget mid-execution degrades to `abstain` -> `human`, never silently defaulting to `pass`.
6. `inv_shadow_isolated` — Shadow execution never mutates primary verdict or side effects, and every disagreement is recorded with its trace.

## Verification & Seeded-Defect Counterexamples

### Bounded Model-Checking Proof (Apalache)

```bash
quint verify --max-steps=5 --invariant=inv_all \
  docs/models/decision-graph-execution/decision_graph_execution.qnt
```

- **Checker:** Apalache `0.62.4` (`build: 7954daf`), `VCGen produced 16 verification condition(s)`.
- **Depth:** `--max-steps=5`.
- **Result:** `The outcome is: NoError` — `[ok] No violation found (6866ms)`.

### Simulation & Seeded-Defect Counterexamples

```bash
quint run --max-samples=2000 --max-steps=20 --invariant=inv_all \
  docs/models/decision-graph-execution/decision_graph_execution.qnt
```

Result: `[ok] No violation found (101ms at 19802 traces/second)` across 2,000 traces (max 20 steps).

Every execution invariant is proven load-bearing via concrete counterexamples in `decision_graph_execution_defects.qnt`:

| Seeded Defect Action | Violated Invariant | Result |
| --- | --- | --- |
| `step_defect_cycle_accepted` | `inv_dag_acyclic` | `[violation] Found an issue` |
| `step_defect_memo_stale_cache` | `inv_memoization_faithful` | `[violation] Found an issue` |
| `step_defect_trace_mismatch` | `inv_trace_sound` | `[violation] Found an issue` |
| `step_defect_eager_or_silent_skip` | `inv_short_circuit_lazy` | `[violation] Found an issue` |
| `step_defect_budget_defaults_pass` | `inv_budget_safe` | `[violation] Found an issue` |
| `step_defect_shadow_mutates_primary` | `inv_shadow_isolated` | `[violation] Found an issue` |
