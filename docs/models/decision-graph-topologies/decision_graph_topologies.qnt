// Level 2 Quint Model: Advanced Decision Graph Topologies (e0da/tau#601)
//
// Models safety invariants of all 4 advanced decision-graph topologies:
//   1. Asymmetric two-sided deferral: 0 <= tau_low <= tau_high <= 100;
//      scores in [tau_low, tau_high] yield ABSTAIN -> next tier/human;
//      monotonic risk-coverage as [tau_low, tau_high] widens.
//   2. Router-to-specialist DAG: router only selects statically declared
//      specialist subgraphs; router ABSTAIN falls back to conservative union.
//   3. Confirm-before-escalate diamond: verifier invoked ONLY on leaves
//      triggered by cheap stage; verifier ABSTAIN degrades to human.
//   4. Two-level PR top-k aggregator: never drops a confirmed high/FAIL file
//      below budget k; uninspected overflow above budget escalates explicitly.

module decision_graph_topologies {
  // -------------------------------------------------------------------------
  // Constants & Types
  // -------------------------------------------------------------------------

  pure val PASS: str = "pass"
  pure val FAIL: str = "fail"
  pure val ABSTAIN: str = "abstain"
  pure val SKIPPED: str = "skipped"

  pure val VERDICTS: Set[str] = Set(PASS, FAIL, ABSTAIN)
  pure val BINARY_VERDICTS: Set[str] = Set(PASS, FAIL)
  pure val VERIFIER_STATES: Set[str] = Set(PASS, FAIL, ABSTAIN, SKIPPED)

  pure val DECLARED_SPECIALISTS: Set[str] = Set("security", "perf", "style")
  pure val ROUTER_OUTPUTS: Set[str] = Set("security", "perf", "style", ABSTAIN)

  type DeferralCheck = {
    tau_low: int,
    tau_high: int,
    tau_low_wide: int,
    tau_high_wide: int,
    score: int,
    narrow_verdict: str,
    wide_verdict: str,
    escalated_to: str,     // "none" | "next_tier" | "human"
    human_verdict: str,    // PASS | FAIL
    final_verdict: str,    // PASS | FAIL
  }

  type RouterCheck = {
    router_output: str,              // specialist name | ABSTAIN
    selected_subgraphs: Set[str],
    executed_subgraphs: Set[str],
    fallback_to_union: bool,
  }

  type ConfirmLeafCheck = {
    cheap_verdicts: List[str],       // 3 leaves: PASS (clear) | FAIL/ABSTAIN (triggered)
    verifier_states: List[str],      // SKIPPED on clear leaves, VERDICTS on triggered leaves
    verifier_calls: int,
    expected_calls: int,
    human_verdicts: List[str],       // BINARY_VERDICTS fallback per leaf
    final_leaf_verdicts: List[str],  // BINARY_VERDICTS
    escalated_to_human: List[bool],
  }

  type PrTopKCheck = {
    total_files: int,
    budget_k: int,
    inspected_files: int,
    overflow_files: int,
    confirmed_high_in_budget: bool,
    pr_verdict: str,                 // PASS | FAIL | ABSTAIN
    escalated: bool,
    human_verdict: str,              // PASS | FAIL
    final_verdict: str,              // PASS | FAIL
  }

  // -------------------------------------------------------------------------
  // Pure Topology Helpers
  // -------------------------------------------------------------------------

  pure def eval_band(score: int, lo: int, hi: int): str =
    if (score < lo) PASS
    else if (score > hi) FAIL
    else ABSTAIN

  pure def is_triggered(v: str): bool =
    v != PASS

  pure def eval_confirm_leaf_final(cheap: str, ver: str, human: str): str =
    if (cheap == PASS) PASS
    else if (ver == ABSTAIN) human
    else ver

  pure def eval_confirm_leaf_escalated(cheap: str, ver: str): bool =
    cheap != PASS and ver == ABSTAIN

  // -------------------------------------------------------------------------
  // State Variables
  // -------------------------------------------------------------------------

  var deferral_checks: Set[DeferralCheck]
  var router_checks: Set[RouterCheck]
  var confirm_checks: Set[ConfirmLeafCheck]
  var pr_topk_checks: Set[PrTopKCheck]

  // -------------------------------------------------------------------------
  // Init
  // -------------------------------------------------------------------------

  action init = all {
    deferral_checks' = Set(),
    router_checks' = Set(),
    confirm_checks' = Set(),
    pr_topk_checks' = Set(),
  }

  // -------------------------------------------------------------------------
  // Transitions
  // -------------------------------------------------------------------------

  action check_asymmetric_deferral = {
    nondet tau_low = oneOf(Set(20, 30, 40))
    nondet tau_high = oneOf(Set(60, 70, 80))
    nondet delta_lo = oneOf(Set(0, 10, 20))
    nondet delta_hi = oneOf(Set(0, 10, 20))
    nondet score = oneOf(Set(0, 15, 25, 35, 50, 65, 75, 85, 100))
    nondet escalation_target = oneOf(Set("next_tier", "human"))
    nondet human_v = oneOf(BINARY_VERDICTS)

    val tau_low_wide = tau_low - delta_lo
    val tau_high_wide = tau_high + delta_hi
    val narrow_v = eval_band(score, tau_low, tau_high)
    val wide_v = eval_band(score, tau_low_wide, tau_high_wide)
    val deferred = narrow_v == ABSTAIN

    val rec: DeferralCheck = {
      tau_low: tau_low,
      tau_high: tau_high,
      tau_low_wide: tau_low_wide,
      tau_high_wide: tau_high_wide,
      score: score,
      narrow_verdict: narrow_v,
      wide_verdict: wide_v,
      escalated_to: if (deferred) escalation_target else "none",
      human_verdict: human_v,
      final_verdict: if (deferred) human_v else narrow_v,
    }
    all {
      deferral_checks' = deferral_checks.union(Set(rec)),
      router_checks' = router_checks,
      confirm_checks' = confirm_checks,
      pr_topk_checks' = pr_topk_checks,
    }
  }

  action check_router_specialist = {
    nondet router_out = oneOf(ROUTER_OUTPUTS)
    val is_abstain = router_out == ABSTAIN
    val selected = if (is_abstain) Set() else Set(router_out)
    val executed = if (is_abstain) DECLARED_SPECIALISTS else selected
    val rec: RouterCheck = {
      router_output: router_out,
      selected_subgraphs: selected,
      executed_subgraphs: executed,
      fallback_to_union: is_abstain,
    }
    all {
      deferral_checks' = deferral_checks,
      router_checks' = router_checks.union(Set(rec)),
      confirm_checks' = confirm_checks,
      pr_topk_checks' = pr_topk_checks,
    }
  }

  action check_confirm_before_escalate = {
    nondet c0 = oneOf(VERDICTS)
    nondet c1 = oneOf(VERDICTS)
    nondet c2 = oneOf(VERDICTS)
    nondet v0 = oneOf(VERDICTS)
    nondet v1 = oneOf(VERDICTS)
    nondet v2 = oneOf(VERDICTS)
    nondet h0 = oneOf(BINARY_VERDICTS)
    nondet h1 = oneOf(BINARY_VERDICTS)
    nondet h2 = oneOf(BINARY_VERDICTS)

    val vs0 = if (is_triggered(c0)) v0 else SKIPPED
    val vs1 = if (is_triggered(c1)) v1 else SKIPPED
    val vs2 = if (is_triggered(c2)) v2 else SKIPPED

    val calls =
      (if (is_triggered(c0)) 1 else 0) +
      (if (is_triggered(c1)) 1 else 0) +
      (if (is_triggered(c2)) 1 else 0)

    val rec: ConfirmLeafCheck = {
      cheap_verdicts: [c0, c1, c2],
      verifier_states: [vs0, vs1, vs2],
      verifier_calls: calls,
      expected_calls: calls,
      human_verdicts: [h0, h1, h2],
      final_leaf_verdicts: [
        eval_confirm_leaf_final(c0, vs0, h0),
        eval_confirm_leaf_final(c1, vs1, h1),
        eval_confirm_leaf_final(c2, vs2, h2),
      ],
      escalated_to_human: [
        eval_confirm_leaf_escalated(c0, vs0),
        eval_confirm_leaf_escalated(c1, vs1),
        eval_confirm_leaf_escalated(c2, vs2),
      ],
    }
    all {
      deferral_checks' = deferral_checks,
      router_checks' = router_checks,
      confirm_checks' = confirm_checks.union(Set(rec)),
      pr_topk_checks' = pr_topk_checks,
    }
  }

  action check_pr_topk_aggregator = {
    nondet total = oneOf(Set(1, 2, 3, 4, 5, 6))
    nondet k = oneOf(Set(1, 2, 3, 4))
    nondet high_in_budget = oneOf(Set(true, false))
    nondet human_v = oneOf(BINARY_VERDICTS)

    val inspected = if (total <= k) total else k
    val overflow = if (total > k) total - k else 0
    val pr_v =
      if (high_in_budget) FAIL
      else if (overflow > 0) ABSTAIN
      else PASS
    val esc = pr_v == ABSTAIN

    val rec: PrTopKCheck = {
      total_files: total,
      budget_k: k,
      inspected_files: inspected,
      overflow_files: overflow,
      confirmed_high_in_budget: high_in_budget,
      pr_verdict: pr_v,
      escalated: esc,
      human_verdict: human_v,
      final_verdict: if (esc) human_v else pr_v,
    }
    all {
      deferral_checks' = deferral_checks,
      router_checks' = router_checks,
      confirm_checks' = confirm_checks,
      pr_topk_checks' = pr_topk_checks.union(Set(rec)),
    }
  }

  action step = any {
    check_asymmetric_deferral,
    check_router_specialist,
    check_confirm_before_escalate,
    check_pr_topk_aggregator,
  }

  // -------------------------------------------------------------------------
  // Invariants
  // -------------------------------------------------------------------------

  // 1. Asymmetric two-sided deferral safety & monotonic risk-coverage
  val inv_asymmetric_deferral_safe = deferral_checks.forall(d =>
    val in_band = d.score >= d.tau_low and d.score <= d.tau_high
    and {
      0 <= d.tau_low_wide,
      d.tau_low_wide <= d.tau_low,
      d.tau_low <= d.tau_high,
      d.tau_high <= d.tau_high_wide,
      d.tau_high_wide <= 100,
      d.narrow_verdict == eval_band(d.score, d.tau_low, d.tau_high),
      d.wide_verdict == eval_band(d.score, d.tau_low_wide, d.tau_high_wide),
      in_band implies (
        d.narrow_verdict == ABSTAIN
          and d.escalated_to.in(Set("next_tier", "human"))
          and d.final_verdict == d.human_verdict
      ),
      not(in_band) implies (
        d.narrow_verdict != ABSTAIN
          and d.escalated_to == "none"
          and d.final_verdict == d.narrow_verdict
      ),
      // Monotonicity: widening [tau_low, tau_high] never reduces deferral or creates new auto-decisions
      (d.narrow_verdict == ABSTAIN) implies (d.wide_verdict == ABSTAIN),
      (d.wide_verdict == PASS) implies (d.narrow_verdict == PASS),
      (d.wide_verdict == FAIL) implies (d.narrow_verdict == FAIL),
    }
  )

  // 2. Router-to-specialist safety
  val inv_router_specialist_safe = router_checks.forall(r =>
    and {
      r.selected_subgraphs.subseteq(DECLARED_SPECIALISTS),
      r.executed_subgraphs.subseteq(DECLARED_SPECIALISTS),
      (r.router_output == ABSTAIN) implies (
        r.fallback_to_union and r.executed_subgraphs == DECLARED_SPECIALISTS
      ),
      (r.router_output != ABSTAIN) implies (
        not(r.fallback_to_union)
          and r.router_output.in(DECLARED_SPECIALISTS)
          and r.executed_subgraphs == Set(r.router_output)
      ),
    }
  )

  // 3. Confirm-before-escalate faithfulness
  val inv_confirm_before_escalate_faithful = confirm_checks.forall(c =>
    val expected_count =
      (if (is_triggered(c.cheap_verdicts[0])) 1 else 0) +
      (if (is_triggered(c.cheap_verdicts[1])) 1 else 0) +
      (if (is_triggered(c.cheap_verdicts[2])) 1 else 0)
    and {
      c.verifier_calls == expected_count,
      // Leaf 0
      (c.cheap_verdicts[0] == PASS) implies (c.verifier_states[0] == SKIPPED and c.final_leaf_verdicts[0] == PASS),
      (c.cheap_verdicts[0] != PASS) implies (c.verifier_states[0] != SKIPPED),
      (c.cheap_verdicts[0] != PASS and c.verifier_states[0] == ABSTAIN) implies (
        c.escalated_to_human[0] and c.final_leaf_verdicts[0] == c.human_verdicts[0]
      ),
      // Leaf 1
      (c.cheap_verdicts[1] == PASS) implies (c.verifier_states[1] == SKIPPED and c.final_leaf_verdicts[1] == PASS),
      (c.cheap_verdicts[1] != PASS) implies (c.verifier_states[1] != SKIPPED),
      (c.cheap_verdicts[1] != PASS and c.verifier_states[1] == ABSTAIN) implies (
        c.escalated_to_human[1] and c.final_leaf_verdicts[1] == c.human_verdicts[1]
      ),
      // Leaf 2
      (c.cheap_verdicts[2] == PASS) implies (c.verifier_states[2] == SKIPPED and c.final_leaf_verdicts[2] == PASS),
      (c.cheap_verdicts[2] != PASS) implies (c.verifier_states[2] != SKIPPED),
      (c.cheap_verdicts[2] != PASS and c.verifier_states[2] == ABSTAIN) implies (
        c.escalated_to_human[2] and c.final_leaf_verdicts[2] == c.human_verdicts[2]
      ),
    }
  )

  // 4. Two-level PR top-k aggregator safety
  val inv_pr_topk_aggregator_safe = pr_topk_checks.forall(p =>
    and {
      p.inspected_files <= p.budget_k,
      p.inspected_files + p.overflow_files == p.total_files,
      // Never drop a confirmed high/FAIL file below budget k
      p.confirmed_high_in_budget implies (p.pr_verdict == FAIL and p.final_verdict == FAIL),
      // Any uninspected overflow above budget escalates explicitly rather than silently marking clean
      (not(p.confirmed_high_in_budget) and p.overflow_files > 0) implies (
        p.pr_verdict == ABSTAIN and p.escalated and p.final_verdict == p.human_verdict
      ),
      // Clean PR only when no high/FAIL in budget and zero uninspected overflow
      (not(p.confirmed_high_in_budget) and p.overflow_files == 0) implies (
        p.pr_verdict == PASS and not(p.escalated) and p.final_verdict == PASS
      ),
    }
  )

  val inv_all = and {
    inv_asymmetric_deferral_safe,
    inv_router_specialist_safe,
    inv_confirm_before_escalate_faithful,
    inv_pr_topk_aggregator_safe,
  }
}
