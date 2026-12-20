// Seeded-defect companion for decision_graph_execution.qnt (e0da/tau#601).
//
// Each `step_defect_*` action introduces one intentional violation of a core
// execution invariant so Apalache / Quint proves every invariant is load-bearing.

module decision_graph_execution_defects {
  import types.* from "./types"
  import decision_graph_execution.* from "./execution"

  // Defect 1: Accepts a cyclic graph instead of refusing it -> violates inv_dag_acyclic
  action step_defect_cycle_accepted = {
    val rec: DagCheck = {
      edges: Set((0, 1), (1, 0)),
      has_cycle: true,
      accepted: true,
      terminated: false,
      steps: 10,
    }
    all {
      dag_checks' = dag_checks.union(Set(rec)),
      memo_checks' = memo_checks,
      trace_checks' = trace_checks,
      lazy_checks' = lazy_checks,
      budget_checks' = budget_checks,
      shadow_checks' = shadow_checks,
    }
  }

  // Defect 2: Stale memo cache yields wrong root verdict -> violates inv_memoization_faithful
  action step_defect_memo_stale_cache = {
    val rec: MemoCheck = {
      shared_verdict: FAIL,
      a_verdict: FAIL,
      b_verdict: FAIL,
      memo_root_verdict: PASS,
      tree_root_verdict: FAIL,
      shared_eval_count: 1,
    }
    all {
      dag_checks' = dag_checks,
      memo_checks' = memo_checks.union(Set(rec)),
      trace_checks' = trace_checks,
      lazy_checks' = lazy_checks,
      budget_checks' = budget_checks,
      shadow_checks' = shadow_checks,
    }
  }

  // Defect 3: Trace records parent PASS despite FAIL child -> violates inv_trace_sound
  action step_defect_trace_mismatch = {
    val rec: TraceCheck = {
      combinator: "all",
      child_verdicts: [PASS, FAIL, PASS],
      recorded_parent_verdict: PASS,
    }
    all {
      dag_checks' = dag_checks,
      memo_checks' = memo_checks,
      trace_checks' = trace_checks.union(Set(rec)),
      lazy_checks' = lazy_checks,
      budget_checks' = budget_checks,
      shadow_checks' = shadow_checks,
    }
  }

  // Defect 4: Sequence evaluates past FAIL (or silently marks PASS instead of SKIPPED) -> violates inv_short_circuit_lazy
  action step_defect_eager_or_silent_skip = {
    val rec: LazyCheck = {
      kind: "sequence",
      inputs: [FAIL, PASS, PASS],
      node_states: [FAIL, PASS, PASS],
      result: FAIL,
    }
    all {
      dag_checks' = dag_checks,
      memo_checks' = memo_checks,
      trace_checks' = trace_checks,
      lazy_checks' = lazy_checks.union(Set(rec)),
      budget_checks' = budget_checks,
      shadow_checks' = shadow_checks,
    }
  }

  // Defect 5: Budget exhaustion silently defaults to PASS -> violates inv_budget_safe
  action step_defect_budget_defaults_pass = {
    val rec: BudgetCheck = {
      budget: 2,
      step_costs: [2, 2, 2],
      consumed: 2,
      exhausted: true,
      degraded_verdict: PASS,
      human_verdict: FAIL,
      final_verdict: PASS,
      resolved_by: "graph",
    }
    all {
      dag_checks' = dag_checks,
      memo_checks' = memo_checks,
      trace_checks' = trace_checks,
      lazy_checks' = lazy_checks,
      budget_checks' = budget_checks.union(Set(rec)),
      shadow_checks' = shadow_checks,
    }
  }

  // Defect 6: Shadow execution mutates primary verdict -> violates inv_shadow_isolated
  action step_defect_shadow_mutates_primary = {
    val rec: ShadowCheck = {
      primary_verdict_before: PASS,
      primary_verdict_after: FAIL,
      primary_side_effects_before: 1,
      primary_side_effects_after: 1,
      shadow_verdict: FAIL,
      disagreement: true,
      disagreement_recorded: true,
      shadow_trace_recorded: true,
    }
    all {
      dag_checks' = dag_checks,
      memo_checks' = memo_checks,
      trace_checks' = trace_checks,
      lazy_checks' = lazy_checks,
      budget_checks' = budget_checks,
      shadow_checks' = shadow_checks.union(Set(rec)),
    }
  }
}
