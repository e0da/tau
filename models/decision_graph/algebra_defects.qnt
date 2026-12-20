// Seeded Defect Counterexamples for Decision Graph Composition Algebra (e0da/tau#601)
//
// Each action intentionally breaks one of the 8 laws to prove Apalache catches it.

module decision_graph_defects {
  import types.* from "./types"
  import decision_graph.* from "./algebra"

  // Defect 1 (breaks Law 1): order-dependent combinator returns first element instead of all.
  action step_defect_order_dependent = {
    val va = [FAIL, PASS, PASS]
    val vb = [PASS, FAIL, PASS]
    val rec = {
      verdicts_a: va,
      verdicts_b: vb,
      k: 2,
      all_a: FAIL,
      all_b: PASS,
      any_a: PASS,
      any_b: PASS,
      kofn_a: PASS,
      kofn_b: PASS,
    }
    all {
      leaf_evals' = leaf_evals,
      order_checks' = order_checks.union(Set(rec)),
      sequence_checks' = sequence_checks,
      monotonicity_checks' = monotonicity_checks,
      kofn_endpoint_checks' = kofn_endpoint_checks,
      branch_checks' = branch_checks,
      map_checks' = map_checks,
      fallback_checks' = fallback_checks,
      pr_ready_evals' = pr_ready_evals,
      risk_evals' = risk_evals,
    }
  }

  // Defect 2 (breaks Law 2): sequence short-circuits on abstain and returns pass instead of fail.
  action step_defect_sequence_mismatch = {
    val vs = [ABSTAIN, FAIL, PASS]
    val costs = [1, 5, 25]
    val rec = {
      verdicts: vs,
      costs: costs,
      seq_verdict: ABSTAIN,
      full_verdict: FAIL,
      seq_cost: 1,
      full_cost: 31,
    }
    all {
      leaf_evals' = leaf_evals,
      order_checks' = order_checks,
      sequence_checks' = sequence_checks.union(Set(rec)),
      monotonicity_checks' = monotonicity_checks,
      kofn_endpoint_checks' = kofn_endpoint_checks,
      branch_checks' = branch_checks,
      map_checks' = map_checks,
      fallback_checks' = fallback_checks,
      pr_ready_evals' = pr_ready_evals,
      risk_evals' = risk_evals,
    }
  }

  // Defect 3 (breaks Law 3): all ignores fail when majority pass.
  action step_defect_all_ignores_fail = {
    val rec = {
      ci_green: FAIL,
      approved: PASS,
      no_unresolved_threads: PASS,
      carried_approval_patch_id: PASS,
      not_draft: PASS,
      verdict: PASS,
    }
    all {
      leaf_evals' = leaf_evals,
      order_checks' = order_checks,
      sequence_checks' = sequence_checks,
      monotonicity_checks' = monotonicity_checks,
      kofn_endpoint_checks' = kofn_endpoint_checks,
      branch_checks' = branch_checks,
      map_checks' = map_checks,
      fallback_checks' = fallback_checks,
      pr_ready_evals' = pr_ready_evals.union(Set(rec)),
      risk_evals' = risk_evals,
    }
  }

  // Defect 4 (breaks Law 4): all treats abstain as pass.
  action step_defect_all_abstain_passes = {
    val rec = {
      ci_green: PASS,
      approved: ABSTAIN,
      no_unresolved_threads: PASS,
      carried_approval_patch_id: PASS,
      not_draft: PASS,
      verdict: PASS,
    }
    all {
      leaf_evals' = leaf_evals,
      order_checks' = order_checks,
      sequence_checks' = sequence_checks,
      monotonicity_checks' = monotonicity_checks,
      kofn_endpoint_checks' = kofn_endpoint_checks,
      branch_checks' = branch_checks,
      map_checks' = map_checks,
      fallback_checks' = fallback_checks,
      pr_ready_evals' = pr_ready_evals.union(Set(rec)),
      risk_evals' = risk_evals,
    }
  }

  // Defect 5 (breaks Law 5): non-monotonic combinator moves from pass to fail when input improves.
  action step_defect_non_monotonic = {
    val rec = {
      before: [ABSTAIN, PASS, PASS],
      after: [PASS, PASS, PASS],
      k: 2,
      all_before: ABSTAIN,
      all_after: FAIL,
      any_before: PASS,
      any_after: PASS,
      kofn_before: PASS,
      kofn_after: PASS,
    }
    all {
      leaf_evals' = leaf_evals,
      order_checks' = order_checks,
      sequence_checks' = sequence_checks,
      monotonicity_checks' = monotonicity_checks.union(Set(rec)),
      kofn_endpoint_checks' = kofn_endpoint_checks,
      branch_checks' = branch_checks,
      map_checks' = map_checks,
      fallback_checks' = fallback_checks,
      pr_ready_evals' = pr_ready_evals,
      risk_evals' = risk_evals,
    }
  }

  // Defect 6 (breaks Law 6): k-of-n with k = n disagrees with all.
  action step_defect_kofn_endpoint_mismatch = {
    val rec = {
      verdicts: [PASS, PASS, ABSTAIN],
      k_eq_n: FAIL,
      all_v: ABSTAIN,
      k_eq_1: PASS,
      any_v: PASS,
    }
    all {
      leaf_evals' = leaf_evals,
      order_checks' = order_checks,
      sequence_checks' = sequence_checks,
      monotonicity_checks' = monotonicity_checks,
      kofn_endpoint_checks' = kofn_endpoint_checks.union(Set(rec)),
      branch_checks' = branch_checks,
      map_checks' = map_checks,
      fallback_checks' = fallback_checks,
      pr_ready_evals' = pr_ready_evals,
      risk_evals' = risk_evals,
    }
  }

  // Defect 7 (breaks Law 7): fallback ends in abstain without a human terminal.
  action step_defect_non_terminating_fallback = {
    val rec = {
      primary: ABSTAIN,
      secondary: ABSTAIN,
      human_verdict: PASS,
      final_verdict: ABSTAIN,
      resolved_by: "secondary",
      depth: 2,
    }
    all {
      leaf_evals' = leaf_evals,
      order_checks' = order_checks,
      sequence_checks' = sequence_checks,
      monotonicity_checks' = monotonicity_checks,
      kofn_endpoint_checks' = kofn_endpoint_checks,
      branch_checks' = branch_checks,
      map_checks' = map_checks,
      fallback_checks' = fallback_checks.union(Set(rec)),
      pr_ready_evals' = pr_ready_evals,
      risk_evals' = risk_evals,
    }
  }

  // Defect 8 (breaks Law 8): branch jumps to an undeclared dynamic node ID.
  action step_defect_branch_undeclared_target = {
    val rec = {
      declared_nodes: Set(1, 2, 3),
      selected_target: 99,
      depth: 1,
      terminal_verdict: PASS,
      resolved_by_human: false,
    }
    all {
      leaf_evals' = leaf_evals,
      order_checks' = order_checks,
      sequence_checks' = sequence_checks,
      monotonicity_checks' = monotonicity_checks,
      kofn_endpoint_checks' = kofn_endpoint_checks,
      branch_checks' = branch_checks.union(Set(rec)),
      map_checks' = map_checks,
      fallback_checks' = fallback_checks,
      pr_ready_evals' = pr_ready_evals,
      risk_evals' = risk_evals,
    }
  }
}
