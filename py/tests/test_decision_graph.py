"""Unit and exhaustive property tests for py/tau/domain/decision_graph.py (#601).

Verifies all 8 Quint-proven laws, #598 leaf metadata separation, all 7 combinators,
both worked examples (tau pr ready and risk decomposition), and shadow runner.
"""

from __future__ import annotations

import itertools
import subprocess
from pathlib import Path

import pytest

from tau.domain.decision_graph import (
    ABSTAIN,
    FAIL,
    MAX_DEPTH,
    PASS,
    DagNodeSpec,
    FileRiskLeaves,
    SequenceStep,
    TraceNode,
    Verdict,
    collapse_risk_to_binary,
    compute_brier_score,
    compute_ece,
    eval_all,
    eval_any,
    eval_branch,
    eval_fallback,
    eval_k_of_n,
    eval_map,
    eval_sequence,
    evaluate_asymmetric_deferral,
    evaluate_confirm_before_escalate,
    evaluate_dag_traced,
    evaluate_leaf,
    evaluate_pr_ready,
    evaluate_pr_ready_traced,
    evaluate_pr_risk_map,
    evaluate_pr_topk_aggregator,
    evaluate_risk_decomposition,
    evaluate_risk_decomposition_traced,
    evaluate_router_specialist,
    evaluate_triage_branch,
    exact_mcnemar_pvalue,
    paired_bootstrap_calibration_ci,
    paired_exact_mcnemar,
    render_trace,
    run_shadow,
    run_shadow_traced,
    trace_all,
    trace_any,
    trace_branch,
    trace_fallback,
    trace_k_of_n,
    trace_leaf,
    trace_map,
    trace_sequence,
    verdict_rank,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
ALL_VERDICTS: tuple[Verdict, ...] = (FAIL, ABSTAIN, PASS)


def test_leaf_metadata_598_and_human_terminal() -> None:
    s1 = evaluate_leaf(
        name="touches_auth",
        kind="system_one",
        raw_verdict=PASS,
        confidence=0.50,
        max_prob=0.75,
        min_confidence=0.60,
        cost=5.0,
    )
    assert s1.verdict == ABSTAIN
    assert s1.confidence == 0.50
    assert s1.max_prob == 0.75

    human = evaluate_leaf(name="human_review", kind="human", raw_verdict=FAIL, cost=100.0)
    assert human.verdict == FAIL

    with pytest.raises(ValueError, match="human leaf cannot abstain"):
        evaluate_leaf(name="human_review", kind="human", raw_verdict=ABSTAIN)


def test_law1_order_invariance() -> None:
    for vs in itertools.product(ALL_VERDICTS, repeat=3):
        for perm in itertools.permutations(vs):
            assert eval_all(vs) == eval_all(perm)
            assert eval_any(vs) == eval_any(perm)
            for k in (1, 2, 3):
                assert eval_k_of_n(k, vs) == eval_k_of_n(k, perm)


def test_law2_sequence_short_circuit_and_cost() -> None:
    costs = (1.0, 5.0, 25.0)
    full_cost = sum(costs)
    for vs in itertools.product(ALL_VERDICTS, repeat=3):
        calls = 0

        def _make_eval(v: Verdict) -> object:
            def _fn() -> Verdict:
                nonlocal calls
                calls += 1
                return v

            return _fn

        steps = [
            SequenceStep(name=f"s{i}", cost=costs[i], evaluator=_make_eval(vs[i]))  # type: ignore[arg-type]
            for i in range(3)
        ]
        outcome = eval_sequence(steps)
        assert outcome.verdict == eval_all(vs)
        assert outcome.total_cost <= full_cost
        assert outcome.evaluated_count == calls
        if vs[0] == FAIL:
            assert outcome.evaluated_count == 1
            assert outcome.total_cost == 1.0


def test_law3_fail_dominates_all_and_law4_abstain_never_passes() -> None:
    for vs in itertools.product(ALL_VERDICTS, repeat=4):
        result = eval_all(vs)
        if FAIL in vs:
            assert result == FAIL
        elif ABSTAIN in vs:
            assert result == ABSTAIN
        else:
            assert result == PASS


def test_law5_monotonicity() -> None:
    for v0, v1, v2 in itertools.product(ALL_VERDICTS, repeat=3):
        before = (v0, v1, v2)
        for v0_next in ALL_VERDICTS:
            if verdict_rank(v0_next) < verdict_rank(v0):
                continue
            after = (v0_next, v1, v2)
            assert verdict_rank(eval_all(after)) >= verdict_rank(eval_all(before))
            assert verdict_rank(eval_any(after)) >= verdict_rank(eval_any(before))
            for k in (1, 2, 3):
                assert verdict_rank(eval_k_of_n(k, after)) >= verdict_rank(eval_k_of_n(k, before))


def test_law6_k_of_n_endpoints() -> None:
    for vs in itertools.product(ALL_VERDICTS, repeat=4):
        assert eval_k_of_n(len(vs), vs) == eval_all(vs)
        assert eval_k_of_n(1, vs) == eval_any(vs)


def test_law7_termination_and_fallback() -> None:
    outcome = eval_fallback(
        [
            ("primary", lambda: ABSTAIN),
            ("secondary", lambda: ABSTAIN),
            ("human", lambda: PASS),
        ]
    )
    assert outcome.verdict == PASS
    assert outcome.resolved_by == "human"
    assert outcome.depth == 3 <= MAX_DEPTH

    with pytest.raises(ValueError, match="exhausted"):
        eval_fallback([("primary", lambda: ABSTAIN)])

    with pytest.raises(ValueError, match="exceeds max_depth"):
        eval_fallback([("n", lambda: PASS)] * (MAX_DEPTH + 1))


def test_law8_branch_static_targets() -> None:
    declared = frozenset({"fast_path", "deep_review"})
    assert (
        eval_branch(declared_nodes=declared, target="fast_path", evaluator=lambda _: PASS) == PASS
    )

    with pytest.raises(ValueError, match="not in declared_nodes"):
        eval_branch(declared_nodes=declared, target="undeclared", evaluator=lambda _: PASS)

    with pytest.raises(ValueError, match="exceeds max_depth"):
        eval_branch(
            declared_nodes=declared,
            target="fast_path",
            evaluator=lambda _: PASS,
            depth=MAX_DEPTH + 1,
        )


def test_map_combinator_reducers() -> None:
    items: list[Verdict] = [PASS, ABSTAIN, PASS]
    assert eval_map(items, lambda x: x, reducer="all") == ABSTAIN
    assert eval_map(items, lambda x: x, reducer="any") == PASS
    assert eval_map(items, lambda x: x, reducer="k_of_n", k=2) == PASS


def test_worked_example_pr_ready() -> None:
    assert (
        evaluate_pr_ready(
            ci_green=PASS,
            approved=PASS,
            no_unresolved_threads=PASS,
            carried_approval_patch_id=PASS,
            not_draft=PASS,
        )
        == PASS
    )
    assert (
        evaluate_pr_ready(
            ci_green=PASS,
            approved=PASS,
            no_unresolved_threads=ABSTAIN,
            carried_approval_patch_id=PASS,
            not_draft=PASS,
        )
        == ABSTAIN
    )
    assert (
        evaluate_pr_ready(
            ci_green=FAIL,
            approved=PASS,
            no_unresolved_threads=ABSTAIN,
            carried_approval_patch_id=PASS,
            not_draft=PASS,
        )
        == FAIL
    )


def test_worked_example_risk_decomposition() -> None:
    high = evaluate_risk_decomposition(
        touches_accounting=FAIL,
        touches_auth=PASS,
        touches_data_migration=ABSTAIN,
        touches_public_api=FAIL,
        missing_tests=FAIL,
    )
    assert high.risk_label == "high"
    assert high.resolved_by == "combiner"

    low = evaluate_risk_decomposition(
        touches_accounting=FAIL,
        touches_auth=FAIL,
        touches_data_migration=FAIL,
        touches_public_api=FAIL,
        missing_tests=FAIL,
    )
    assert low.risk_label == "low"
    assert low.resolved_by == "combiner"

    escalated = evaluate_risk_decomposition(
        touches_accounting=FAIL,
        touches_auth=ABSTAIN,
        touches_data_migration=FAIL,
        touches_public_api=FAIL,
        missing_tests=FAIL,
        human_verdict=PASS,
    )
    assert escalated.combined_verdict == ABSTAIN
    assert escalated.final_verdict == PASS
    assert escalated.risk_label == "high"
    assert escalated.resolved_by == "human_review"


def test_shadow_runner_reproducible_vs_flaky() -> None:
    repro = run_shadow(
        case_id="case-1",
        legacy_fn=lambda: PASS,
        graph_fn=lambda: FAIL,
    )
    assert repro.live_verdict == PASS
    assert not repro.agreed
    assert repro.reproducible_disagreement is not None
    assert repro.reproducible_disagreement.case_id == "case-1"

    calls = 0

    def _flaky_graph() -> Verdict:
        nonlocal calls
        calls += 1
        return FAIL if calls == 1 else PASS

    flaky = run_shadow(
        case_id="case-2",
        legacy_fn=lambda: PASS,
        graph_fn=_flaky_graph,
    )
    assert flaky.live_verdict == PASS
    assert not flaky.agreed
    assert flaky.reproducible_disagreement is None


def test_cue_schemas_and_risk_config_vet() -> None:
    res_schema = subprocess.run(
        ["cue", "vet", "schemas/decision_graph.cue"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_schema.returncode == 0, res_schema.stderr

    exported = subprocess.run(
        ["cue", "export", "config/classifiers/pr_file_risk_decomposed.cue", "--out", "json"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert exported.returncode == 0, exported.stderr

    res_bundle = subprocess.run(
        ["cue", "vet", "-c", "-d", "#TaskBundle", "schemas/classification.cue", "json:", "-"],
        cwd=REPO_ROOT,
        input=exported.stdout,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_bundle.returncode == 0, res_bundle.stderr


def test_collapse_risk_to_binary() -> None:
    assert collapse_risk_to_binary("low") == "low"
    assert collapse_risk_to_binary("moderate") == "low"
    assert collapse_risk_to_binary("0") == "low"
    assert collapse_risk_to_binary("1") == "low"
    assert collapse_risk_to_binary("high") == "high"
    assert collapse_risk_to_binary("critical") == "high"
    assert collapse_risk_to_binary("2") == "high"
    assert collapse_risk_to_binary("3") == "high"
    assert collapse_risk_to_binary("abstain") == "abstain"
    assert collapse_risk_to_binary("human_review") == "abstain"
    with pytest.raises(ValueError, match="Unknown risk label"):
        collapse_risk_to_binary("unknown")


def test_exact_mcnemar_pvalue_and_paired_counts() -> None:
    assert exact_mcnemar_pvalue(0, 0) == pytest.approx(1.0)
    assert exact_mcnemar_pvalue(1, 0) == pytest.approx(1.0)
    assert exact_mcnemar_pvalue(0, 5) == pytest.approx(2.0 / 32.0)
    assert exact_mcnemar_pvalue(0, 6) == pytest.approx(2.0 / 64.0)
    assert exact_mcnemar_pvalue(1, 9) == pytest.approx(2.0 * (1 + 10) / 1024.0)
    assert exact_mcnemar_pvalue(3, 7) == pytest.approx(exact_mcnemar_pvalue(7, 3))

    with pytest.raises(ValueError, match="non-negative"):
        exact_mcnemar_pvalue(-1, 2)

    base = [True, True, False, False, False, False, False, False]
    cand = [True, False, True, True, True, True, True, True]
    res = paired_exact_mcnemar(base, cand)
    assert res.n == 8
    assert res.both_true == 1
    assert res.baseline_only == 1
    assert res.candidate_only == 6
    assert res.both_false == 0
    assert res.p_value == pytest.approx(exact_mcnemar_pvalue(1, 6))

    with pytest.raises(ValueError, match="Length mismatch"):
        paired_exact_mcnemar([True], [True, False])


def test_paired_bootstrap_calibration_ci_determinism_and_bounds() -> None:
    # Candidate is strictly better calibrated than baseline on n=20 examples.
    base_probs = [0.95] * 10 + [0.90] * 10
    base_outcomes = [True] * 10 + [False] * 10
    cand_probs = [0.95] * 18 + [0.60] * 2
    cand_outcomes = [True] * 18 + [False] * 2

    assert compute_brier_score(cand_probs, cand_outcomes) < compute_brier_score(
        base_probs, base_outcomes
    )
    assert compute_ece(cand_probs, cand_outcomes) < compute_ece(base_probs, base_outcomes)

    ci1 = paired_bootstrap_calibration_ci(
        base_probs,
        base_outcomes,
        cand_probs,
        cand_outcomes,
        n_resamples=500,
        seed=42,
    )
    ci2 = paired_bootstrap_calibration_ci(
        base_probs,
        base_outcomes,
        cand_probs,
        cand_outcomes,
        n_resamples=500,
        seed=42,
    )
    assert ci1 == ci2
    assert ci1.n == 20
    assert ci1.brier_delta < 0.0
    assert ci1.brier_ci_low <= ci1.brier_delta <= ci1.brier_ci_high < 0.0
    assert ci1.ece_delta < 0.0
    assert ci1.ece_ci_low <= ci1.ece_delta <= ci1.ece_ci_high < 0.0


def test_mcnemar_clamp_and_calibration_guards() -> None:
    # When baseline_only == candidate_only > 0, 2 * tail > 1.0 and must clamp to 1.0.
    assert exact_mcnemar_pvalue(5, 5) == pytest.approx(1.0)

    with pytest.raises(ValueError, match="non-empty and equal length"):
        compute_brier_score([], [])
    with pytest.raises(ValueError, match="non-empty and equal length"):
        compute_brier_score([0.5], [True, False])
    with pytest.raises(ValueError, match="must be in"):
        compute_brier_score([1.5], [True])

    with pytest.raises(ValueError, match="non-empty and equal length"):
        compute_ece([], [])
    with pytest.raises(ValueError, match="num_bins must be >= 1"):
        compute_ece([0.5], [True], num_bins=0)
    with pytest.raises(ValueError, match="must be in"):
        compute_ece([-0.1], [False])

    with pytest.raises(ValueError, match="non-empty and have equal length"):
        paired_bootstrap_calibration_ci([], [], [], [])
    with pytest.raises(ValueError, match="non-empty and have equal length"):
        paired_bootstrap_calibration_ci([0.5], [True], [0.5, 0.6], [True, False])
    with pytest.raises(ValueError, match="n_resamples must be >= 1"):
        paired_bootstrap_calibration_ci([0.5], [True], [0.5], [True], n_resamples=0)


def test_trace_combinators_algebraic_equivalence() -> None:
    for vs in itertools.product(ALL_VERDICTS, repeat=3):
        nodes = [TraceNode(node_id=f"n{i}", kind="leaf", verdict=v) for i, v in enumerate(vs)]
        assert trace_all(nodes).verdict == eval_all(vs)
        assert trace_any(nodes).verdict == eval_any(vs)
        for k in (1, 2, 3):
            assert trace_k_of_n(k, nodes).verdict == eval_k_of_n(k, vs)

        steps = [
            SequenceStep(name=f"s{i}", cost=float(i + 1), evaluator=lambda v=v: v)
            for i, v in enumerate(vs)
        ]
        assert trace_sequence(steps).verdict == eval_sequence(steps).verdict

        for reducer in ("all", "any", "k_of_n"):
            assert (
                trace_map(
                    vs,
                    lambda v: TraceNode(node_id="item", kind="leaf", verdict=v),
                    reducer=reducer,  # type: ignore[arg-type]
                    k=2,
                ).verdict
                == eval_map(vs, lambda v: v, reducer=reducer, k=2)  # type: ignore[arg-type]
            )

    declared = frozenset({"a", "b"})
    for v in ALL_VERDICTS:
        assert trace_branch(
            declared_nodes=declared,
            target="a",
            evaluator=lambda t, v=v: TraceNode(node_id=t, kind="leaf", verdict=v),
        ).verdict == eval_branch(declared_nodes=declared, target="a", evaluator=lambda _, v=v: v)

    for v0, v1 in itertools.product(ALL_VERDICTS, (PASS, FAIL)):
        tr = trace_fallback(
            [
                ("first", lambda v0=v0: TraceNode(node_id="first", kind="leaf", verdict=v0)),
                ("human", lambda v1=v1: TraceNode(node_id="human", kind="human", verdict=v1)),
            ]
        )
        ev = eval_fallback([("first", lambda v0=v0: v0), ("human", lambda v1=v1: v1)])
        assert tr.verdict == ev.verdict


def test_trace_sequence_short_circuit_records_skipped_steps() -> None:
    calls: list[str] = []

    def _step(name: str, v: Verdict) -> SequenceStep:
        def _fn() -> Verdict:
            calls.append(name)
            return v

        return SequenceStep(name=name, cost=10.0, evaluator=_fn)

    trace = trace_sequence([_step("cheap", FAIL), _step("medium", PASS), _step("expensive", PASS)])
    assert calls == ["cheap"]
    assert trace.verdict == FAIL
    assert trace.short_circuited is True
    assert "saved=20" in trace.reason
    assert len(trace.children) == 3
    assert trace.children[0].short_circuited is False
    assert trace.children[1].short_circuited is True
    assert trace.children[2].short_circuited is True


def test_trace_branch_static_targets_and_depth() -> None:
    declared = frozenset({"fast_path", "deep_review"})
    with pytest.raises(ValueError, match="not in declared_nodes"):
        trace_branch(
            declared_nodes=declared,
            target="undeclared",
            evaluator=lambda t: TraceNode(node_id=t, kind="leaf", verdict=PASS),
        )
    with pytest.raises(ValueError, match="exceeds max_depth"):
        trace_branch(
            declared_nodes=declared,
            target="fast_path",
            evaluator=lambda t: TraceNode(node_id=t, kind="leaf", verdict=PASS),
            depth=MAX_DEPTH + 1,
        )


def test_worked_example_risk_decomposition_traced_and_render_determinism() -> None:
    auth_leaf = evaluate_leaf(
        name="touches_auth",
        kind="system_one",
        raw_verdict=PASS,
        confidence=0.90,
        max_prob=0.95,
        evidence="modifies token verification",
    )
    decision, trace = evaluate_risk_decomposition_traced(
        touches_accounting=FAIL,
        touches_auth=auth_leaf,
        touches_data_migration=FAIL,
        touches_public_api=FAIL,
        missing_tests=FAIL,
    )
    assert decision.risk_label == "high"
    assert trace.verdict == PASS
    assert trace.children[0].reason == "triggered: touches_auth"
    assert trace.children[1].node_id == "human_review"
    assert trace.children[1].short_circuited is True

    rendered1 = render_trace(trace)
    rendered2 = render_trace(trace)
    assert rendered1 == rendered2
    assert "touches_auth -> pass (conf=0.90, p=0.95, modifies token verification)" in rendered1
    assert "SHORT-CIRCUITED" in rendered1


def test_pr_risk_map_per_file_trace() -> None:
    files = [
        FileRiskLeaves(
            path="docs/README.md",
            touches_accounting=FAIL,
            touches_auth=FAIL,
            touches_data_migration=FAIL,
            touches_public_api=FAIL,
            missing_tests=FAIL,
        ),
        FileRiskLeaves(
            path="py/tau/domain/auth.py",
            touches_accounting=FAIL,
            touches_auth=PASS,
            touches_data_migration=FAIL,
            touches_public_api=FAIL,
            missing_tests=FAIL,
        ),
    ]
    trace = evaluate_pr_risk_map(files)
    assert trace.kind == "map"
    assert trace.verdict == PASS
    assert [c.node_id for c in trace.children] == ["docs/README.md", "py/tau/domain/auth.py"]
    assert trace.children[0].verdict == FAIL
    assert trace.children[1].verdict == PASS


def test_triage_branch_and_fallback_to_human() -> None:
    fast_trace = evaluate_triage_branch(
        precheck_fast_path=True,
        fast_path_fn=lambda: TraceNode(node_id="fast_path", kind="heuristic", verdict=PASS),
        deep_review_fn=lambda: TraceNode(node_id="deep_review", kind="system_one", verdict=FAIL),
        human_verdict=FAIL,
    )
    assert fast_trace.verdict == PASS
    assert "target=fast_path" in fast_trace.reason
    assert "resolved_by=branch_triage" in fast_trace.reason

    escalated = evaluate_triage_branch(
        precheck_fast_path=False,
        fast_path_fn=lambda: TraceNode(node_id="fast_path", kind="heuristic", verdict=PASS),
        deep_review_fn=lambda: TraceNode(node_id="deep_review", kind="system_one", verdict=ABSTAIN),
        human_verdict=FAIL,
    )
    assert escalated.verdict == FAIL
    assert "target=deep_review" in escalated.reason
    assert "resolved_by=human_review" in escalated.reason


def test_pr_ready_traced_and_shadow_disagreement_trace() -> None:
    res = run_shadow_traced(
        case_id="pr-601",
        legacy_fn=lambda: PASS,
        graph_trace_fn=lambda: evaluate_pr_ready_traced(
            ci_green=PASS,
            approved=PASS,
            no_unresolved_threads=FAIL,
            carried_approval_patch_id=PASS,
            not_draft=PASS,
        ),
    )
    assert res.shadow.live_verdict == PASS
    assert res.shadow.shadow_verdict == FAIL
    assert res.shadow.agreed is False
    assert res.shadow.reproducible_disagreement is not None
    assert "failed: no_unresolved_threads" in res.graph_trace.reason
    assert "no_unresolved_threads -> fail" in render_trace(res.graph_trace)


def test_trace_leaf_helper() -> None:
    leaf = evaluate_leaf(
        name="missing_tests",
        kind="system_one",
        raw_verdict=PASS,
        confidence=0.82,
        max_prob=0.91,
        evidence="no test diff",
    )
    node = trace_leaf(leaf)
    assert node.node_id == "missing_tests"
    assert node.confidence == 0.82
    assert node.max_prob == 0.91
    assert node.reason == "no test diff"


def test_evaluate_dag_traced_refuses_cycles_including_4_cycle() -> None:
    four_cycle = {
        "n0": DagNodeSpec(node_id="n0", kind="all", children=("n1",)),
        "n1": DagNodeSpec(node_id="n1", kind="all", children=("n2",)),
        "n2": DagNodeSpec(node_id="n2", kind="all", children=("n3",)),
        "n3": DagNodeSpec(node_id="n3", kind="all", children=("n0",)),
    }
    with pytest.raises(ValueError, match="Cycle detected"):
        evaluate_dag_traced(four_cycle, root_id="n0")

    self_loop = {"n0": DagNodeSpec(node_id="n0", kind="any", children=("n0",))}
    with pytest.raises(ValueError, match="Cycle detected"):
        evaluate_dag_traced(self_loop, root_id="n0")


def test_evaluate_dag_traced_diamond_memoization_matches_tree() -> None:
    for shared_v, a_v, b_v in itertools.product((PASS, FAIL, ABSTAIN), repeat=3):
        calls = {"shared": 0}

        def _eval_shared(v: Verdict = shared_v, counter: dict[str, int] = calls) -> Verdict:
            counter["shared"] += 1
            return v

        nodes = {
            "shared": DagNodeSpec(node_id="shared", kind="leaf", evaluator=_eval_shared),
            "a": DagNodeSpec(node_id="a", kind="leaf", evaluator=lambda v=a_v: v),
            "b": DagNodeSpec(node_id="b", kind="leaf", evaluator=lambda v=b_v: v),
            "left": DagNodeSpec(node_id="left", kind="any", children=("shared", "a")),
            "right": DagNodeSpec(node_id="right", kind="any", children=("shared", "b")),
            "root": DagNodeSpec(node_id="root", kind="all", children=("left", "right")),
        }
        res = evaluate_dag_traced(nodes, root_id="root")
        expected_tree = eval_all((eval_any((shared_v, a_v)), eval_any((shared_v, b_v))))
        assert res.verdict == expected_tree
        assert res.resolved_by == "graph"
        assert res.budget_exhausted is False
        assert calls["shared"] == 1
        assert res.eval_counts["shared"] == 1


def test_evaluate_dag_traced_budget_exhaustion_degrades_to_human() -> None:
    nodes = {
        "a": DagNodeSpec(node_id="a", kind="leaf", evaluator=lambda: PASS, cost=2),
        "b": DagNodeSpec(node_id="b", kind="leaf", evaluator=lambda: PASS, cost=2),
        "root": DagNodeSpec(node_id="root", kind="all", children=("a", "b"), cost=1),
    }
    pending = evaluate_dag_traced(nodes, root_id="root", max_steps=3)
    assert pending.budget_exhausted is True
    assert pending.resolved_by == "human"
    assert pending.verdict == ABSTAIN
    assert pending.steps_consumed <= 3

    resolved = evaluate_dag_traced(nodes, root_id="root", max_steps=3, human_verdict=FAIL)
    assert resolved.budget_exhausted is True
    assert resolved.resolved_by == "human"
    assert resolved.verdict == FAIL
    assert resolved.steps_consumed <= 3


def test_risk_decomposition_k_of_n_modes() -> None:
    kwargs: dict[str, Verdict] = {
        "touches_accounting": PASS,
        "touches_auth": PASS,
        "touches_data_migration": FAIL,
        "touches_public_api": FAIL,
        "missing_tests": FAIL,
    }
    d1, t1 = evaluate_risk_decomposition_traced(**kwargs, k=1)
    d2, t2 = evaluate_risk_decomposition_traced(**kwargs, k=2)
    d3, t3 = evaluate_risk_decomposition_traced(**kwargs, k=3)
    assert d1.risk_label == "high"
    assert t1.children[0].kind == "any"
    assert d2.risk_label == "high"
    assert t2.children[0].kind == "k_of_n"
    assert d3.risk_label == "low"
    assert t3.children[0].kind == "k_of_n"
    assert evaluate_risk_decomposition(**kwargs, k=2).risk_label == "high"
    assert evaluate_risk_decomposition(**kwargs, k=3).risk_label == "low"


def test_asymmetric_deferral_thresholds_and_escalation() -> None:
    calls = 0

    def _next_tier(verdict: Verdict) -> object:
        def _fn() -> TraceNode:
            nonlocal calls
            calls += 1
            return TraceNode(node_id="next_tier", kind="system_one", verdict=verdict)

        return _fn

    low = evaluate_asymmetric_deferral(0.15, 0.20, 0.80, _next_tier(FAIL), FAIL)  # type: ignore[arg-type]
    assert low.verdict == PASS
    assert low.short_circuited is True
    assert calls == 0

    high = evaluate_asymmetric_deferral(0.85, 0.20, 0.80, _next_tier(PASS), PASS)  # type: ignore[arg-type]
    assert high.verdict == FAIL
    assert high.short_circuited is True
    assert calls == 0

    mid_resolved = evaluate_asymmetric_deferral(0.20, 0.20, 0.80, _next_tier(PASS), FAIL)  # type: ignore[arg-type]
    assert mid_resolved.verdict == PASS
    assert calls == 1
    assert "resolved_by=next_tier" in mid_resolved.reason

    mid_escalated = evaluate_asymmetric_deferral(0.80, 0.20, 0.80, _next_tier(ABSTAIN), FAIL)  # type: ignore[arg-type]
    assert mid_escalated.verdict == FAIL
    assert calls == 2
    assert "resolved_by=human_review" in mid_escalated.reason

    with pytest.raises(ValueError, match="tau_low <= tau_high"):
        evaluate_asymmetric_deferral(0.5, 0.8, 0.2, lambda: PASS, PASS)
    with pytest.raises(ValueError, match="must be in"):
        evaluate_asymmetric_deferral(0.5, -0.1, 0.8, lambda: PASS, PASS)
    with pytest.raises(ValueError, match="must be in"):
        evaluate_asymmetric_deferral(0.5, 0.2, 1.1, lambda: PASS, PASS)
    with pytest.raises(ValueError, match="human_verdict"):
        evaluate_asymmetric_deferral(0.5, 0.2, 0.8, lambda: PASS, ABSTAIN)


def test_router_specialist_validation_and_union_fallback() -> None:
    calls: list[str] = []

    def _spec(name: str, verdict: Verdict) -> object:
        def _fn() -> TraceNode:
            calls.append(name)
            return TraceNode(node_id=name, kind="system_one", verdict=verdict)

        return _fn

    subgraphs = {
        "auth": _spec("auth", FAIL),
        "docs": _spec("docs", PASS),
    }

    routed = evaluate_router_specialist(
        router_fn=lambda: (PASS, ("docs",)),
        specialist_subgraphs=subgraphs,  # type: ignore[arg-type]
        union_fallback_fn=lambda: TraceNode(node_id="union", kind="any", verdict=FAIL),
    )
    assert routed.verdict == PASS
    assert calls == ["docs"]
    assert "resolved_by=specialists(docs)" in routed.reason

    union_calls = 0

    def _union() -> TraceNode:
        nonlocal union_calls
        union_calls += 1
        return TraceNode(node_id="union", kind="any", verdict=FAIL)

    abstained = evaluate_router_specialist(
        router_fn=lambda: (ABSTAIN, ()),
        specialist_subgraphs=subgraphs,  # type: ignore[arg-type]
        union_fallback_fn=_union,
    )
    assert abstained.verdict == FAIL
    assert union_calls == 1
    assert "resolved_by=union_fallback" in abstained.reason

    with pytest.raises(ValueError, match="not in specialist_subgraphs"):
        evaluate_router_specialist(
            router_fn=lambda: (PASS, ("unknown_specialist",)),
            specialist_subgraphs=subgraphs,  # type: ignore[arg-type]
            union_fallback_fn=_union,
        )


def test_confirm_before_escalate_skips_clear_and_escalates_abstain() -> None:
    verifier_calls: list[str] = []

    def _verifier(leaf_id: str) -> Verdict:
        verifier_calls.append(leaf_id)
        if leaf_id == "auth":
            return FAIL
        if leaf_id == "migration":
            return ABSTAIN
        return PASS

    trace = evaluate_confirm_before_escalate(
        cheap_leaves=[
            ("docs", PASS),
            ("tests", PASS),
            ("auth", FAIL),
            ("migration", ABSTAIN),
        ],
        verifier_fn=_verifier,
        human_verdict=PASS,
    )
    assert verifier_calls == ["auth", "migration"]
    assert trace.verdict == FAIL

    # Verifier ABSTAIN must escalate to human_verdict, never silently clear.
    abstain_calls: list[str] = []
    escalated_fail = evaluate_confirm_before_escalate(
        cheap_leaves=[("docs", PASS), ("api", ABSTAIN)],
        verifier_fn=lambda lid: (abstain_calls.append(lid), ABSTAIN)[1],
        human_verdict=FAIL,
    )
    assert abstain_calls == ["api"]
    assert escalated_fail.verdict == FAIL

    with pytest.raises(ValueError, match="human_verdict"):
        evaluate_confirm_before_escalate([("a", PASS)], lambda _: PASS, ABSTAIN)


def test_pr_topk_aggregator_preserves_fail_and_escalates_overflow() -> None:
    # Confirmed FAIL within budget_k is never dropped, even with overflow.
    with_fail = evaluate_pr_topk_aggregator(
        file_verdicts=[("a.py", PASS), ("b.py", FAIL), ("c.py", PASS)],
        budget_k=2,
        human_verdict=PASS,
    )
    assert with_fail.verdict == FAIL
    assert "resolved_by=topk_files" in with_fail.reason

    # Uninspected overflow above budget_k escalates explicitly rather than silently passing.
    overflow_escalated = evaluate_pr_topk_aggregator(
        file_verdicts=[("a.py", PASS), ("b.py", PASS), ("c.py", PASS)],
        budget_k=2,
        human_verdict=FAIL,
    )
    assert overflow_escalated.verdict == FAIL
    assert "resolved_by=human_review" in overflow_escalated.reason
    assert "overflow=1" in overflow_escalated.reason

    # Within budget_k and all PASS -> PASS without human review.
    clean = evaluate_pr_topk_aggregator(
        file_verdicts=[("a.py", PASS), ("b.py", PASS)],
        budget_k=2,
        human_verdict=FAIL,
    )
    assert clean.verdict == PASS
    assert "resolved_by=topk_files" in clean.reason

    with pytest.raises(ValueError, match="budget_k must be >= 0"):
        evaluate_pr_topk_aggregator([("a.py", PASS)], -1, PASS)
    with pytest.raises(ValueError, match="human_verdict"):
        evaluate_pr_topk_aggregator([("a.py", PASS)], 1, ABSTAIN)
