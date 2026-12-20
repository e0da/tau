// Seeded-defect companion for decision_graph_topologies.qnt (e0da/tau#601).
//
// Each `step_defect_*` action introduces one intentional violation of a topology
// invariant so Apalache / Quint proves every invariant is load-bearing.

module decision_graph_topologies_defects {
  import types.* from "./types"
  import decision_graph_topologies.* from "./topologies"

  // Defect 1: Score inside [tau_low, tau_high] silently yields PASS instead of ABSTAIN -> violates inv_asymmetric_deferral_safe
  action step_defect_deferral_silent_pass = {
    val rec: DeferralCheck = {
      tau_low: 30,
      tau_high: 70,
      tau_low_wide: 20,
      tau_high_wide: 80,
      score: 50,
      narrow_verdict: PASS,
      wide_verdict: ABSTAIN,
      escalated_to: "none",
      human_verdict: FAIL,
      final_verdict: PASS,
    }
    all {
      deferral_checks' = deferral_checks.union(Set(rec)),
      router_checks' = router_checks,
      confirm_checks' = confirm_checks,
      pr_topk_checks' = pr_topk_checks,
    }
  }

  // Defect 2: Router ABSTAIN silently skips risk checks instead of falling back to full union -> violates inv_router_specialist_safe
  action step_defect_router_abstain_skips = {
    val rec: RouterCheck = {
      router_output: ABSTAIN,
      selected_subgraphs: Set(),
      executed_subgraphs: Set("style"),
      fallback_to_union: false,
    }
    all {
      deferral_checks' = deferral_checks,
      router_checks' = router_checks.union(Set(rec)),
      confirm_checks' = confirm_checks,
      pr_topk_checks' = pr_topk_checks,
    }
  }

  // Defect 3: Verifier called on clear leaf OR verifier ABSTAIN silently clears risk -> violates inv_confirm_before_escalate_faithful
  action step_defect_confirm_wasted_or_silent_clear = {
    val rec: ConfirmLeafCheck = {
      cheap_verdicts: [PASS, FAIL, PASS],
      verifier_states: [PASS, ABSTAIN, SKIPPED],
      verifier_calls: 2,
      expected_calls: 1,
      human_verdicts: [PASS, FAIL, PASS],
      final_leaf_verdicts: [PASS, PASS, PASS],
      escalated_to_human: [false, false, false],
    }
    all {
      deferral_checks' = deferral_checks,
      router_checks' = router_checks,
      confirm_checks' = confirm_checks.union(Set(rec)),
      pr_topk_checks' = pr_topk_checks,
    }
  }

  // Defect 4: Uninspected overflow above budget k silently marks PR clean (PASS) -> violates inv_pr_topk_aggregator_safe
  action step_defect_pr_topk_silent_overflow = {
    val rec: PrTopKCheck = {
      total_files: 6,
      budget_k: 3,
      inspected_files: 3,
      overflow_files: 3,
      confirmed_high_in_budget: false,
      pr_verdict: PASS,
      escalated: false,
      human_verdict: FAIL,
      final_verdict: PASS,
    }
    all {
      deferral_checks' = deferral_checks,
      router_checks' = router_checks,
      confirm_checks' = confirm_checks,
      pr_topk_checks' = pr_topk_checks.union(Set(rec)),
    }
  }
}
