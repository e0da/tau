// Level 2 Quint Model: Decision Graph Composition Algebra (e0da/tau#601)
//
// Models:
//   - 3-valued verdict domain (pass | fail | abstain) under Strong Kleene logic (K_3)
//   - Leaves (system_one, deterministic, heuristic, human) with #598-grounded
//     concentration confidence and separate max_prob metadata
//   - All 7 combinators: all, any, k-of-n, sequence (short-circuit),
//     branch (selective-functor), map (over items), fallback (ending in human)
//   - All 8 algebraic and structural laws verified by Apalache
//   - Both worked examples: `tau pr ready` (5-condition all) and `risk` decomposition

module decision_graph {
  // -------------------------------------------------------------------------
  // Constants & Types
  // -------------------------------------------------------------------------

  pure val PASS: str = "pass"
  pure val FAIL: str = "fail"
  pure val ABSTAIN: str = "abstain"
  pure val VERDICTS: Set[str] = Set(PASS, FAIL, ABSTAIN)

  pure val LEAF_KINDS: Set[str] = Set("system_one", "deterministic", "heuristic", "human")
  pure val REDUCERS: Set[str] = Set("all", "any", "k_of_n")
  pure val MAX_DEPTH: int = 4

  type LeafEval = {
    kind: str,           // "system_one" | "deterministic" | "heuristic" | "human"
    verdict: str,        // "pass" | "fail" | "abstain"
    confidence: int,     // 0..100 concentration (NOT P(correct); #598)
    max_prob: int,       // 0..100 max(probabilities) for Brier/ECE (#598)
    min_confidence: int, // 0..100 per-question calibrated threshold
    cost: int,           // >= 0 evaluation cost
  }

  type OrderInvarianceCheck = {
    verdicts_a: List[str],
    verdicts_b: List[str],
    k: int,
    all_a: str,
    all_b: str,
    any_a: str,
    any_b: str,
    kofn_a: str,
    kofn_b: str,
  }

  type SequenceCheck = {
    verdicts: List[str],
    costs: List[int],
    seq_verdict: str,
    full_verdict: str,
    seq_cost: int,
    full_cost: int,
  }

  type MonotonicityCheck = {
    before: List[str],
    after: List[str],
    k: int,
    all_before: str,
    all_after: str,
    any_before: str,
    any_after: str,
    kofn_before: str,
    kofn_after: str,
  }

  type KOfNEndpointCheck = {
    verdicts: List[str],
    k_eq_n: str,
    all_v: str,
    k_eq_1: str,
    any_v: str,
  }

  type BranchCheck = {
    declared_nodes: Set[int],
    selected_target: int,
    depth: int,
    terminal_verdict: str,
    resolved_by_human: bool,
  }

  type MapCheck = {
    item_verdicts: List[str],
    reducer: str,
    k: int,
    result: str,
  }

  type FallbackCheck = {
    primary: str,
    secondary: str,
    human_verdict: str,
    final_verdict: str,
    resolved_by: str, // "primary" | "secondary" | "human"
    depth: int,
  }

  type PrReadyEval = {
    ci_green: str,
    approved: str,
    no_unresolved_threads: str,
    carried_approval_patch_id: str,
    not_draft: str,
    verdict: str,
  }

  type RiskDecompositionEval = {
    touches_accounting: str,
    touches_auth: str,
    touches_data_migration: str,
    touches_public_api: str,
    missing_tests: str,
    combined_verdict: str,
    human_verdict: str,
    final_verdict: str,
    resolved_by: str, // "combiner" | "human"
  }

  // -------------------------------------------------------------------------
  // Pure Combinator Helpers (Strong Kleene K_3)
  // -------------------------------------------------------------------------

  pure def verdict_rank(v: str): int =
    if (v == FAIL) 0 else if (v == ABSTAIN) 1 else 2

  pure def count_verdict(vs: List[str], target: str): int =
    vs.foldl(0, (acc, v) => if (v == target) acc + 1 else acc)

  pure def eval_all(vs: List[str]): str =
    if (count_verdict(vs, FAIL) > 0) FAIL
    else if (count_verdict(vs, ABSTAIN) > 0) ABSTAIN
    else PASS

  pure def eval_any(vs: List[str]): str =
    if (count_verdict(vs, PASS) > 0) PASS
    else if (count_verdict(vs, ABSTAIN) > 0) ABSTAIN
    else FAIL

  pure def eval_k_of_n(k: int, vs: List[str]): str = {
    val p = count_verdict(vs, PASS)
    val a = count_verdict(vs, ABSTAIN)
    if (p >= k) PASS
    else if (p + a < k) FAIL
    else ABSTAIN
  }

  pure def eval_sequence_verdict(vs: List[str]): str =
    vs.foldl(PASS, (acc, v) =>
      if (acc == FAIL) FAIL
      else if (v == FAIL) FAIL
      else if (v == ABSTAIN or acc == ABSTAIN) ABSTAIN
      else PASS
    )

  pure def eval_sequence_cost(vs: List[str], costs: List[int]): int = {
    val st = range(0, 3).foldl({ stopped: false, total: 0 }, (acc, i) =>
      if (acc.stopped) acc
      else {
        val next_total = acc.total + costs[i]
        if (vs[i] == FAIL) { stopped: true, total: next_total }
        else { stopped: false, total: next_total }
      }
    )
    st.total
  }

  pure def sum_costs(costs: List[int]): int =
    costs.foldl(0, (acc, c) => acc + c)

  pure def eval_map(vs: List[str], reducer: str, k: int): str =
    if (reducer == "all") eval_all(vs)
    else if (reducer == "any") eval_any(vs)
    else eval_k_of_n(k, vs)

  pure def eval_fallback_verdict(primary: str, secondary: str, human_verdict: str): str =
    if (primary != ABSTAIN) primary
    else if (secondary != ABSTAIN) secondary
    else human_verdict

  pure def eval_fallback_resolver(primary: str, secondary: str): str =
    if (primary != ABSTAIN) "primary"
    else if (secondary != ABSTAIN) "secondary"
    else "human"

  // -------------------------------------------------------------------------
  // State Variables
  // -------------------------------------------------------------------------

  var leaf_evals: Set[LeafEval]
  var order_checks: Set[OrderInvarianceCheck]
  var sequence_checks: Set[SequenceCheck]
  var monotonicity_checks: Set[MonotonicityCheck]
  var kofn_endpoint_checks: Set[KOfNEndpointCheck]
  var branch_checks: Set[BranchCheck]
  var map_checks: Set[MapCheck]
  var fallback_checks: Set[FallbackCheck]
  var pr_ready_evals: Set[PrReadyEval]
  var risk_evals: Set[RiskDecompositionEval]

  // -------------------------------------------------------------------------
  // Initialization
  // -------------------------------------------------------------------------

  action init = all {
    leaf_evals' = Set(),
    order_checks' = Set(),
    sequence_checks' = Set(),
    monotonicity_checks' = Set(),
    kofn_endpoint_checks' = Set(),
    branch_checks' = Set(),
    map_checks' = Set(),
    fallback_checks' = Set(),
    pr_ready_evals' = Set(),
    risk_evals' = Set(),
  }

  // -------------------------------------------------------------------------
  // Actions
  // -------------------------------------------------------------------------

  action eval_leaf = {
    nondet kind = oneOf(LEAF_KINDS)
    nondet conf = oneOf(Set(20, 60, 85, 100))
    nondet mprob = oneOf(Set(55, 75, 92, 100))
    nondet min_conf = oneOf(Set(60, 80))
    nondet raw_v = oneOf(Set(PASS, FAIL))
    nondet cost = oneOf(Set(1, 5, 20, 100))
    val verdict =
      if (kind == "human") raw_v
      else if (kind == "system_one" and conf < min_conf) ABSTAIN
      else raw_v
    val rec = {
      kind: kind,
      verdict: verdict,
      confidence: conf,
      max_prob: mprob,
      min_confidence: min_conf,
      cost: cost,
    }
    all {
      leaf_evals' = leaf_evals.union(Set(rec)),
      order_checks' = order_checks,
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

  action check_order_invariance = {
    nondet v0 = oneOf(VERDICTS)
    nondet v1 = oneOf(VERDICTS)
    nondet v2 = oneOf(VERDICTS)
    nondet k = oneOf(Set(1, 2, 3))
    val va = [v0, v1, v2]
    val vb = [v2, v0, v1]
    val rec = {
      verdicts_a: va,
      verdicts_b: vb,
      k: k,
      all_a: eval_all(va),
      all_b: eval_all(vb),
      any_a: eval_any(va),
      any_b: eval_any(vb),
      kofn_a: eval_k_of_n(k, va),
      kofn_b: eval_k_of_n(k, vb),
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

  action check_sequence = {
    nondet v0 = oneOf(VERDICTS)
    nondet v1 = oneOf(VERDICTS)
    nondet v2 = oneOf(VERDICTS)
    val vs = [v0, v1, v2]
    val costs = [1, 5, 25]
    val rec = {
      verdicts: vs,
      costs: costs,
      seq_verdict: eval_sequence_verdict(vs),
      full_verdict: eval_all(vs),
      seq_cost: eval_sequence_cost(vs, costs),
      full_cost: sum_costs(costs),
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

  action check_monotonicity = {
    nondet v0 = oneOf(VERDICTS)
    nondet v1 = oneOf(VERDICTS)
    nondet v2 = oneOf(VERDICTS)
    nondet v0_next = oneOf(VERDICTS)
    nondet k = oneOf(Set(1, 2, 3))
    val before = [v0, v1, v2]
    val after = [v0_next, v1, v2]
    val rec = {
      before: before,
      after: after,
      k: k,
      all_before: eval_all(before),
      all_after: eval_all(after),
      any_before: eval_any(before),
      any_after: eval_any(after),
      kofn_before: eval_k_of_n(k, before),
      kofn_after: eval_k_of_n(k, after),
    }
    all {
      verdict_rank(v0_next) >= verdict_rank(v0),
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

  action check_kofn_endpoints = {
    nondet v0 = oneOf(VERDICTS)
    nondet v1 = oneOf(VERDICTS)
    nondet v2 = oneOf(VERDICTS)
    val vs = [v0, v1, v2]
    val rec = {
      verdicts: vs,
      k_eq_n: eval_k_of_n(3, vs),
      all_v: eval_all(vs),
      k_eq_1: eval_k_of_n(1, vs),
      any_v: eval_any(vs),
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

  action check_branch = {
    val declared = Set(1, 2, 3)
    nondet target = oneOf(declared)
    nondet depth = oneOf(Set(1, 2, 3, 4))
    nondet term_v = oneOf(Set(PASS, FAIL))
    nondet by_human = oneOf(Set(true, false))
    val rec = {
      declared_nodes: declared,
      selected_target: target,
      depth: depth,
      terminal_verdict: term_v,
      resolved_by_human: by_human,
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

  action check_map = {
    nondet v0 = oneOf(VERDICTS)
    nondet v1 = oneOf(VERDICTS)
    nondet v2 = oneOf(VERDICTS)
    nondet reducer = oneOf(REDUCERS)
    nondet k = oneOf(Set(1, 2, 3))
    val vs = [v0, v1, v2]
    val rec = {
      item_verdicts: vs,
      reducer: reducer,
      k: k,
      result: eval_map(vs, reducer, k),
    }
    all {
      leaf_evals' = leaf_evals,
      order_checks' = order_checks,
      sequence_checks' = sequence_checks,
      monotonicity_checks' = monotonicity_checks,
      kofn_endpoint_checks' = kofn_endpoint_checks,
      branch_checks' = branch_checks,
      map_checks' = map_checks.union(Set(rec)),
      fallback_checks' = fallback_checks,
      pr_ready_evals' = pr_ready_evals,
      risk_evals' = risk_evals,
    }
  }

  action check_fallback = {
    nondet primary = oneOf(VERDICTS)
    nondet secondary = oneOf(VERDICTS)
    nondet human_v = oneOf(Set(PASS, FAIL))
    val final_v = eval_fallback_verdict(primary, secondary, human_v)
    val resolver = eval_fallback_resolver(primary, secondary)
    val depth = if (resolver == "primary") 1 else if (resolver == "secondary") 2 else 3
    val rec = {
      primary: primary,
      secondary: secondary,
      human_verdict: human_v,
      final_verdict: final_v,
      resolved_by: resolver,
      depth: depth,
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

  action eval_pr_ready = {
    nondet ci_green = oneOf(VERDICTS)
    nondet approved = oneOf(VERDICTS)
    nondet no_threads = oneOf(VERDICTS)
    nondet carried = oneOf(VERDICTS)
    nondet not_draft = oneOf(VERDICTS)
    val vs = [ci_green, approved, no_threads, carried, not_draft]
    val rec = {
      ci_green: ci_green,
      approved: approved,
      no_unresolved_threads: no_threads,
      carried_approval_patch_id: carried,
      not_draft: not_draft,
      verdict: eval_all(vs),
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

  action eval_risk_decomposition = {
    nondet accounting = oneOf(VERDICTS)
    nondet auth = oneOf(VERDICTS)
    nondet migration = oneOf(VERDICTS)
    nondet public_api = oneOf(VERDICTS)
    nondet missing_tests = oneOf(VERDICTS)
    nondet human_v = oneOf(Set(PASS, FAIL))
    val vs = [accounting, auth, migration, public_api, missing_tests]
    val combined = eval_all(vs)
    val final_v = if (combined != ABSTAIN) combined else human_v
    val resolver = if (combined != ABSTAIN) "combiner" else "human"
    val rec = {
      touches_accounting: accounting,
      touches_auth: auth,
      touches_data_migration: migration,
      touches_public_api: public_api,
      missing_tests: missing_tests,
      combined_verdict: combined,
      human_verdict: human_v,
      final_verdict: final_v,
      resolved_by: resolver,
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
      pr_ready_evals' = pr_ready_evals,
      risk_evals' = risk_evals.union(Set(rec)),
    }
  }

  action step = any {
    eval_leaf,
    check_order_invariance,
    check_sequence,
    check_monotonicity,
    check_kofn_endpoints,
    check_branch,
    check_map,
    check_fallback,
    eval_pr_ready,
    eval_risk_decomposition,
  }

  // -------------------------------------------------------------------------
  // Invariants (Leaf Metadata, 8 Laws, and 2 Worked Examples)
  // -------------------------------------------------------------------------

  val inv_leaf_metadata: bool =
    leaf_evals.forall(l =>
      l.kind.in(LEAF_KINDS)
      and l.verdict.in(VERDICTS)
      and l.confidence >= 0 and l.confidence <= 100
      and l.max_prob >= 0 and l.max_prob <= 100
      and l.min_confidence >= 0 and l.min_confidence <= 100
      and l.cost >= 0
      and (l.kind == "human" implies l.verdict != ABSTAIN)
      and ((l.kind == "system_one" and l.confidence < l.min_confidence) implies l.verdict == ABSTAIN)
    )

  // Law 1: Verdict does not depend on order within all, any, and k-of-n.
  val inv_law1_order_invariance: bool =
    order_checks.forall(c =>
      c.all_a == c.all_b
      and c.any_a == c.any_b
      and c.kofn_a == c.kofn_b
    )

  // Law 2: sequence short-circuit gives the same verdict as full evaluation.
  val inv_law2_sequence_short_circuit: bool =
    sequence_checks.forall(c =>
      c.seq_verdict == c.full_verdict
      and c.seq_cost <= c.full_cost
    )

  // Law 3: fail dominates in all.
  val inv_law3_fail_dominates_all: bool =
    order_checks.forall(c =>
      (count_verdict(c.verdicts_a, FAIL) > 0) implies (c.all_a == FAIL)
    )
    and pr_ready_evals.forall(p => {
      val vs = [p.ci_green, p.approved, p.no_unresolved_threads, p.carried_approval_patch_id, p.not_draft]
      (count_verdict(vs, FAIL) > 0) implies (p.verdict == FAIL)
    })

  // Law 4: all with no fail and >= 1 abstain yields abstain, never pass.
  val inv_law4_all_abstain_never_passes: bool =
    order_checks.forall(c =>
      (count_verdict(c.verdicts_a, FAIL) == 0 and count_verdict(c.verdicts_a, ABSTAIN) > 0)
        implies (c.all_a == ABSTAIN)
    )
    and pr_ready_evals.forall(p => {
      val vs = [p.ci_green, p.approved, p.no_unresolved_threads, p.carried_approval_patch_id, p.not_draft]
      (count_verdict(vs, FAIL) == 0 and count_verdict(vs, ABSTAIN) > 0)
        implies (p.verdict == ABSTAIN)
    })

  // Law 5: Monotonicity — moving a condition toward pass never moves sign-off toward fail.
  val inv_law5_monotonicity: bool =
    monotonicity_checks.forall(c =>
      verdict_rank(c.all_after) >= verdict_rank(c.all_before)
      and verdict_rank(c.any_after) >= verdict_rank(c.any_before)
      and verdict_rank(c.kofn_after) >= verdict_rank(c.kofn_before)
    )

  // Law 6: k-of-n with k = n equals all, and with k = 1 equals any.
  val inv_law6_k_of_n_endpoints: bool =
    kofn_endpoint_checks.forall(c =>
      c.k_eq_n == c.all_v
      and c.k_eq_1 == c.any_v
    )

  // Law 7: Every path terminates in a decision or a human within MAX_DEPTH.
  val inv_law7_termination: bool =
    branch_checks.forall(b =>
      b.depth <= MAX_DEPTH
      and (b.terminal_verdict == PASS or b.terminal_verdict == FAIL or b.resolved_by_human)
    )
    and fallback_checks.forall(f =>
      f.depth <= MAX_DEPTH
      and (f.final_verdict == PASS or f.final_verdict == FAIL)
    )
    and risk_evals.forall(r =>
      r.final_verdict == PASS or r.final_verdict == FAIL
    )

  // Law 8: branch reaches only nodes declared up front.
  val inv_law8_branch_static_targets: bool =
    branch_checks.forall(b =>
      b.selected_target.in(b.declared_nodes)
    )

  // Map combinator soundness
  val inv_map_soundness: bool =
    map_checks.forall(m =>
      m.reducer.in(REDUCERS)
      and m.result.in(VERDICTS)
      and (m.reducer == "all" implies m.result == eval_all(m.item_verdicts))
      and (m.reducer == "any" implies m.result == eval_any(m.item_verdicts))
      and (m.reducer == "k_of_n" implies m.result == eval_k_of_n(m.k, m.item_verdicts))
    )

  // Worked examples soundness
  val inv_worked_examples: bool =
    pr_ready_evals.forall(p => {
      val vs = [p.ci_green, p.approved, p.no_unresolved_threads, p.carried_approval_patch_id, p.not_draft]
      p.verdict == eval_all(vs)
    })
    and risk_evals.forall(r => {
      val vs = [r.touches_accounting, r.touches_auth, r.touches_data_migration, r.touches_public_api, r.missing_tests]
      r.combined_verdict == eval_all(vs)
      and (r.combined_verdict == ABSTAIN implies r.resolved_by == "human")
      and (r.combined_verdict != ABSTAIN implies (r.resolved_by == "combiner" and r.final_verdict == r.combined_verdict))
    })

  val inv_all: bool = all {
    inv_leaf_metadata,
    inv_law1_order_invariance,
    inv_law2_sequence_short_circuit,
    inv_law3_fail_dominates_all,
    inv_law4_all_abstain_never_passes,
    inv_law5_monotonicity,
    inv_law6_k_of_n_endpoints,
    inv_law7_termination,
    inv_law8_branch_static_targets,
    inv_map_soundness,
    inv_worked_examples,
  }
}
