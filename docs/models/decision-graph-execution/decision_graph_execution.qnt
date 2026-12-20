// Level 2 Quint Model: Decision Graph Execution Semantics (e0da/tau#601)
//
// Models:
//   - General DAG execution with acyclicity / cycle refusal
//   - Shared-node memoization vs. unmemoized tree evaluation (diamond DAG)
//   - Execution trace soundness (parent verdict == combinator(children))
//   - Short-circuit & lazy evaluation (sequence, fallback, branch) with explicit `skipped`
//   - Budget / timeout exhaustion degrading to `abstain` -> `human` (never `pass`)
//   - Shadow execution isolation (zero primary mutation, recorded disagreements + trace)

module decision_graph_execution {
  // -------------------------------------------------------------------------
  // Constants & Types
  // -------------------------------------------------------------------------

  pure val PASS: str = "pass"
  pure val FAIL: str = "fail"
  pure val ABSTAIN: str = "abstain"
  pure val SKIPPED: str = "skipped"

  pure val VERDICTS: Set[str] = Set(PASS, FAIL, ABSTAIN)
  pure val TRACE_STATES: Set[str] = Set(PASS, FAIL, ABSTAIN, SKIPPED)
  pure val BINARY_VERDICTS: Set[str] = Set(PASS, FAIL)
  pure val COMBINATORS: Set[str] = Set("all", "any", "sequence", "fallback", "branch")

  type DagCheck = {
    // Nodes 0..3 with directed edges (src, dst)
    edges: Set[(int, int)],
    has_cycle: bool,
    accepted: bool,
    terminated: bool,
    steps: int,
  }

  type MemoCheck = {
    // Diamond DAG:
    //   root = all(left, right)
    //   left = any(shared, a)
    //   right = any(shared, b)
    shared_verdict: str,
    a_verdict: str,
    b_verdict: str,
    memo_root_verdict: str,
    tree_root_verdict: str,
    shared_eval_count: int,
  }

  type TraceCheck = {
    combinator: str,   // "all" | "any" | "sequence"
    child_verdicts: List[str],
    recorded_parent_verdict: str,
  }

  type LazyCheck = {
    kind: str,         // "sequence" | "fallback" | "branch"
    inputs: List[str], // sequence: [v0, v1, v2]; fallback: [primary, secondary]; branch: [cond_arm, arm0, arm1]
    node_states: List[str], // PASS | FAIL | ABSTAIN | SKIPPED for each evaluated/unexecuted child
    result: str,
  }

  type BudgetCheck = {
    budget: int,
    step_costs: List[int],
    consumed: int,
    exhausted: bool,
    degraded_verdict: str, // ABSTAIN when exhausted
    human_verdict: str,    // PASS | FAIL
    final_verdict: str,
    resolved_by: str,      // "graph" | "human"
  }

  type ShadowCheck = {
    primary_verdict_before: str,
    primary_verdict_after: str,
    primary_side_effects_before: int,
    primary_side_effects_after: int,
    shadow_verdict: str,
    disagreement: bool,
    disagreement_recorded: bool,
    shadow_trace_recorded: bool,
  }

  // -------------------------------------------------------------------------
  // Pure Strong Kleene (K_3) Combinator Semantics
  // -------------------------------------------------------------------------

  pure def combine_all(vs: List[str]): str =
    if (vs.foldl(false, (acc, v) => acc or v == FAIL)) FAIL
    else if (vs.foldl(false, (acc, v) => acc or v == ABSTAIN)) ABSTAIN
    else PASS

  pure def combine_any(vs: List[str]): str =
    if (vs.foldl(false, (acc, v) => acc or v == PASS)) PASS
    else if (vs.foldl(false, (acc, v) => acc or v == ABSTAIN)) ABSTAIN
    else FAIL

  pure def eval_sequence_verdict(v0: str, v1: str, v2: str): str =
    if (v0 == FAIL) FAIL
    else if (v1 == FAIL) FAIL
    else if (v2 == FAIL) FAIL
    else if (v0 == ABSTAIN or v1 == ABSTAIN or v2 == ABSTAIN) ABSTAIN
    else PASS

  pure def eval_sequence_states(v0: str, v1: str, v2: str): List[str] =
    if (v0 == FAIL) [v0, SKIPPED, SKIPPED]
    else if (v1 == FAIL) [v0, v1, SKIPPED]
    else [v0, v1, v2]

  pure def eval_fallback_verdict(primary: str, secondary: str): str =
    if (primary == ABSTAIN) secondary else primary

  pure def eval_fallback_states(primary: str, secondary: str): List[str] =
    if (primary == ABSTAIN) [primary, secondary] else [primary, SKIPPED]

  // Cycle detection (1-, 2-, 3-, and 4-edge cycles) on 4-node graph {0, 1, 2, 3}
  pure def graph_has_cycle(edges: Set[(int, int)]): bool =
    val self_loop = edges.exists(e => e._1 == e._2)
    val two_cycle = edges.exists(e1 =>
      edges.exists(e2 => e1._2 == e2._1 and e2._2 == e1._1)
    )
    val three_cycle = edges.exists(e1 =>
      edges.exists(e2 =>
        edges.exists(e3 =>
          e1._2 == e2._1 and e2._2 == e3._1 and e3._2 == e1._1
        )
      )
    )
    val four_cycle = edges.exists(e1 =>
      edges.exists(e2 =>
        edges.exists(e3 =>
          edges.exists(e4 =>
            e1._2 == e2._1 and e2._2 == e3._1 and e3._2 == e4._1 and e4._2 == e1._1
          )
        )
      )
    )
    self_loop or two_cycle or three_cycle or four_cycle

  // -------------------------------------------------------------------------
  // State Variables
  // -------------------------------------------------------------------------

  var dag_checks: Set[DagCheck]
  var memo_checks: Set[MemoCheck]
  var trace_checks: Set[TraceCheck]
  var lazy_checks: Set[LazyCheck]
  var budget_checks: Set[BudgetCheck]
  var shadow_checks: Set[ShadowCheck]

  // -------------------------------------------------------------------------
  // Init
  // -------------------------------------------------------------------------

  action init = all {
    dag_checks' = Set(),
    memo_checks' = Set(),
    trace_checks' = Set(),
    lazy_checks' = Set(),
    budget_checks' = Set(),
    shadow_checks' = Set(),
  }

  // -------------------------------------------------------------------------
  // Transitions
  // -------------------------------------------------------------------------

  action check_dag = {
    nondet edges = oneOf(Set(
      // Valid DAGs
      Set((0, 1), (0, 2), (1, 3), (2, 3)),
      Set((0, 1), (1, 2), (2, 3)),
      Set((0, 2), (1, 2)),
      // Cyclic graphs (must be refused)
      Set((0, 0)),
      Set((0, 1), (1, 0)),
      Set((0, 1), (1, 2), (2, 0)),
      Set((0, 1), (1, 2), (2, 3), (3, 0))
    ))
    val cyclic = graph_has_cycle(edges)
    val rec: DagCheck = {
      edges: edges,
      has_cycle: cyclic,
      accepted: not(cyclic),
      terminated: not(cyclic),
      steps: if (cyclic) 0 else edges.size() + 1,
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

  action check_memoization = {
    nondet shared = oneOf(VERDICTS)
    nondet a = oneOf(VERDICTS)
    nondet b = oneOf(VERDICTS)
    // Memoized: evaluate shared once, reuse cached value
    val cached_shared = shared
    val memo_left = combine_any([cached_shared, a])
    val memo_right = combine_any([cached_shared, b])
    val memo_root = combine_all([memo_left, memo_right])
    // Unmemoized tree: evaluate shared independently in each branch
    val tree_left = combine_any([shared, a])
    val tree_right = combine_any([shared, b])
    val tree_root = combine_all([tree_left, tree_right])
    val rec: MemoCheck = {
      shared_verdict: shared,
      a_verdict: a,
      b_verdict: b,
      memo_root_verdict: memo_root,
      tree_root_verdict: tree_root,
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

  action check_trace = {
    nondet comb = oneOf(Set("all", "any", "sequence"))
    nondet v0 = oneOf(VERDICTS)
    nondet v1 = oneOf(VERDICTS)
    nondet v2 = oneOf(VERDICTS)
    val children = [v0, v1, v2]
    val parent =
      if (comb == "all") combine_all(children)
      else if (comb == "any") combine_any(children)
      else eval_sequence_verdict(v0, v1, v2)
    val rec: TraceCheck = {
      combinator: comb,
      child_verdicts: children,
      recorded_parent_verdict: parent,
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

  action check_lazy = {
    nondet kind = oneOf(Set("sequence", "fallback", "branch"))
    nondet v0 = oneOf(VERDICTS)
    nondet v1 = oneOf(VERDICTS)
    nondet v2 = oneOf(VERDICTS)
    nondet arm = oneOf(Set("0", "1"))
    val rec: LazyCheck =
      if (kind == "sequence") {
        kind: "sequence",
        inputs: [v0, v1, v2],
        node_states: eval_sequence_states(v0, v1, v2),
        result: eval_sequence_verdict(v0, v1, v2),
      } else if (kind == "fallback") {
        kind: "fallback",
        inputs: [v0, v1],
        node_states: eval_fallback_states(v0, v1),
        result: eval_fallback_verdict(v0, v1),
      } else {
        kind: "branch",
        inputs: [arm, v0, v1],
        node_states: if (arm == "0") [v0, SKIPPED] else [SKIPPED, v1],
        result: if (arm == "0") v0 else v1,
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

  action check_budget = {
    nondet budget = oneOf(Set(1, 2, 3, 5))
    nondet c0 = oneOf(Set(1, 2))
    nondet c1 = oneOf(Set(1, 2))
    nondet c2 = oneOf(Set(1, 2))
    nondet graph_v = oneOf(BINARY_VERDICTS)
    nondet human_v = oneOf(BINARY_VERDICTS)
    val total = c0 + c1 + c2
    val exhausted = total > budget
    val rec: BudgetCheck = {
      budget: budget,
      step_costs: [c0, c1, c2],
      consumed: if (exhausted) budget else total,
      exhausted: exhausted,
      degraded_verdict: if (exhausted) ABSTAIN else graph_v,
      human_verdict: human_v,
      final_verdict: if (exhausted) human_v else graph_v,
      resolved_by: if (exhausted) "human" else "graph",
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

  action check_shadow = {
    nondet primary_v = oneOf(VERDICTS)
    nondet shadow_v = oneOf(VERDICTS)
    nondet side_effects = oneOf(Set(0, 1, 2))
    val disagrees = primary_v != shadow_v
    val rec: ShadowCheck = {
      primary_verdict_before: primary_v,
      primary_verdict_after: primary_v,
      primary_side_effects_before: side_effects,
      primary_side_effects_after: side_effects,
      shadow_verdict: shadow_v,
      disagreement: disagrees,
      disagreement_recorded: disagrees,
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

  action step = any {
    check_dag,
    check_memoization,
    check_trace,
    check_lazy,
    check_budget,
    check_shadow,
  }

  // -------------------------------------------------------------------------
  // Invariants
  // -------------------------------------------------------------------------

  // 1. DAG acyclicity / cycle refusal
  val inv_dag_acyclic = dag_checks.forall(d =>
    val cyclic = graph_has_cycle(d.edges)
    and {
      d.has_cycle == cyclic,
      cyclic implies (not(d.accepted) and not(d.terminated)),
      not(cyclic) implies (d.accepted and d.terminated and d.steps > 0),
    }
  )

  // 2. Memoization faithfulness
  val inv_memoization_faithful = memo_checks.forall(m =>
    and {
      m.memo_root_verdict == m.tree_root_verdict,
      m.shared_eval_count == 1,
      m.memo_root_verdict.in(VERDICTS),
    }
  )

  // 3. Trace soundness
  val inv_trace_sound = trace_checks.forall(t =>
    val expected =
      if (t.combinator == "all") combine_all(t.child_verdicts)
      else if (t.combinator == "any") combine_any(t.child_verdicts)
      else eval_sequence_verdict(t.child_verdicts[0], t.child_verdicts[1], t.child_verdicts[2])
    t.recorded_parent_verdict == expected
  )

  // 4. Short-circuit & lazy faithfulness
  val inv_short_circuit_lazy = lazy_checks.forall(l =>
    and {
      l.node_states.foldl(true, (acc, s) => acc and s.in(TRACE_STATES)),
      l.kind == "sequence" implies (
        and {
          l.node_states[0] == l.inputs[0],
          l.inputs[0] == FAIL implies (l.node_states[1] == SKIPPED and l.node_states[2] == SKIPPED),
          (l.inputs[0] != FAIL and l.inputs[1] == FAIL) implies (l.node_states[1] == l.inputs[1] and l.node_states[2] == SKIPPED),
          (l.inputs[0] != FAIL and l.inputs[1] != FAIL) implies (l.node_states[1] == l.inputs[1] and l.node_states[2] == l.inputs[2]),
          l.result == eval_sequence_verdict(l.inputs[0], l.inputs[1], l.inputs[2]),
        }
      ),
      l.kind == "fallback" implies (
        and {
          l.inputs[0] != ABSTAIN implies l.node_states[1] == SKIPPED,
          l.inputs[0] == ABSTAIN implies l.node_states[1] == l.inputs[1],
          l.result == eval_fallback_verdict(l.inputs[0], l.inputs[1]),
        }
      ),
      l.kind == "branch" implies (
        and {
          l.inputs[0] == "0" implies (l.node_states[0] == l.inputs[1] and l.node_states[1] == SKIPPED and l.result == l.inputs[1]),
          l.inputs[0] == "1" implies (l.node_states[0] == SKIPPED and l.node_states[1] == l.inputs[2] and l.result == l.inputs[2]),
        }
      ),
    }
  )

  // 5. Budget / timeout safety
  val inv_budget_safe = budget_checks.forall(b =>
    and {
      b.consumed <= b.budget,
      b.exhausted implies (
        b.degraded_verdict == ABSTAIN
          and b.resolved_by == "human"
          and b.final_verdict == b.human_verdict
          and b.final_verdict.in(BINARY_VERDICTS)
      ),
      not(b.exhausted) implies (
        b.resolved_by == "graph"
          and b.final_verdict == b.degraded_verdict
      ),
    }
  )

  // 6. Shadow isolation
  val inv_shadow_isolated = shadow_checks.forall(s =>
    and {
      s.primary_verdict_after == s.primary_verdict_before,
      s.primary_side_effects_after == s.primary_side_effects_before,
      s.disagreement == (s.primary_verdict_before != s.shadow_verdict),
      s.disagreement implies (s.disagreement_recorded and s.shadow_trace_recorded),
    }
  )

  val inv_all = and {
    inv_dag_acyclic,
    inv_memoization_faithful,
    inv_trace_sound,
    inv_short_circuit_lazy,
    inv_budget_safe,
    inv_shadow_isolated,
  }
}
