"""Tests for the 6-topology Monte Carlo decision-graph benchmark."""

from __future__ import annotations

import pytest

from tau.domain.decision_graph_topologies_sim import (
    COST_HEAVY_MS,
    CascadeThresholds,
    RegretObjective,
    SimulationConfig,
    TopologyBenchmarkRow,
    format_benchmark_markdown,
    pareto_frontier,
    run_all_topologies_benchmark,
    simulate_asymmetric_cascade,
    simulate_confirm_before_escalate,
    simulate_disjunctive_checklist,
    simulate_redundant_sensor_ensemble,
    simulate_router_specialist_dag,
    simulate_two_level_pr_hierarchy,
)


def _is_dominated(candidate: TopologyBenchmarkRow, other: TopologyBenchmarkRow) -> bool:
    return (
        other.mean_cost_ms <= candidate.mean_cost_ms
        and other.fn_rate <= candidate.fn_rate
        and other.fp_rate <= candidate.fp_rate
        and (
            other.mean_cost_ms < candidate.mean_cost_ms
            or other.fn_rate < candidate.fn_rate
            or other.fp_rate < candidate.fp_rate
        )
    )


def test_determinism_under_fixed_seed() -> None:
    run_a = run_all_topologies_benchmark(config=SimulationConfig(trials=300, seed=42))
    run_b = run_all_topologies_benchmark(config=SimulationConfig(trials=300, seed=42))
    run_c = run_all_topologies_benchmark(config=SimulationConfig(trials=300, seed=99))

    assert run_a == run_b
    assert run_a != run_c


def test_regret_objective_matches_formula() -> None:
    obj = RegretObjective(cost_weight=1e-5, fn_penalty=10.0, fp_penalty=1.0)
    cfg = SimulationConfig(trials=400, seed=42, objective=obj)
    rows = simulate_redundant_sensor_ensemble(regime="redundant_sensor", config=cfg)
    for row in rows:
        expected = (
            obj.cost_weight * row.mean_cost_ms
            + obj.fn_penalty * row.fn_rate
            + obj.fp_penalty * row.fp_rate
        )
        assert row.regret == pytest.approx(expected, rel=1e-12)


def test_redundant_ensemble_disjunctive_3_of_5_destroys_recall() -> None:
    cfg = SimulationConfig(trials=2_000, seed=42)
    disj = simulate_redundant_sensor_ensemble(
        regime="disjunctive_cause",
        k_values=(1, 2, 3),
        config=cfg,
    )
    by_variant = {r.variant: r for r in disj}
    assert by_variant["1-of-5"].recall > 0.80
    assert by_variant["3-of-5"].recall < 0.15
    assert by_variant["1-of-5"].recall - by_variant["3-of-5"].recall > 0.65

    red = simulate_redundant_sensor_ensemble(
        regime="redundant_sensor",
        k_values=(1, 2, 3),
        config=cfg,
    )
    red_by_variant = {r.variant: r for r in red}
    assert red_by_variant["3-of-5"].fp_rate < red_by_variant["1-of-5"].fp_rate * 0.15
    assert red_by_variant["3-of-5"].recall > 0.90


def test_disjunctive_checklist_completeness_and_fp_monotonicity() -> None:
    cfg = SimulationConfig(trials=2_000, seed=42)
    rows = simulate_disjunctive_checklist(
        regime="disjunctive_cause",
        completeness_values=(0.60, 0.80, 0.95, 1.00),
        per_leaf_fp_values=(0.02, 0.05),
        config=cfg,
    )
    low_fp = [r for r in rows if r.variant.endswith("fp=0.02")]
    high_fp = [r for r in rows if r.variant.endswith("fp=0.05")]

    recalls = [r.recall for r in low_fp]
    assert recalls[0] < recalls[1] < recalls[2] < recalls[3]

    for lo, hi in zip(low_fp, high_fp, strict=True):
        assert hi.fp_rate > lo.fp_rate


def test_router_specialist_fallback_on_abstain_prevents_silent_fn() -> None:
    cfg = SimulationConfig(trials=2_000, seed=42)
    with_fallback = simulate_router_specialist_dag(
        regime="disjunctive_cause",
        router_accuracies=(0.75, 0.85, 0.95),
        fallback_on_abstain=True,
        config=cfg,
    )
    without_fallback = simulate_router_specialist_dag(
        regime="disjunctive_cause",
        router_accuracies=(0.75, 0.85, 0.95),
        fallback_on_abstain=False,
        config=cfg,
    )

    for fb, no_fb in zip(with_fallback, without_fallback, strict=True):
        assert fb.fn_rate < no_fb.fn_rate - 0.05
        assert fb.recall > no_fb.recall + 0.05

    assert with_fallback[0].recall < with_fallback[1].recall < with_fallback[2].recall


def test_asymmetric_cascade_beats_symmetric_under_10x_fn_penalty() -> None:
    obj = RegretObjective(cost_weight=1e-5, fn_penalty=10.0, fp_penalty=1.0)
    cfg = SimulationConfig(trials=2_000, seed=42, objective=obj)
    thresholds = (
        CascadeThresholds(label="symmetric(0.35,0.65)", tau_low=0.35, tau_high=0.65),
        CascadeThresholds(label="asymmetric(0.15,0.65)", tau_low=0.15, tau_high=0.65),
    )
    for regime in ("redundant_sensor", "disjunctive_cause"):
        rows = simulate_asymmetric_cascade(
            regime=regime,
            thresholds_list=thresholds,
            config=cfg,
        )
        sym, asym = rows
        assert asym.fn_rate < sym.fn_rate
        assert asym.regret < sym.regret


def test_confirm_before_escalate_cuts_fp_without_hurting_recall() -> None:
    cfg = SimulationConfig(trials=2_000, seed=42)
    for regime in ("redundant_sensor", "disjunctive_cause"):
        rows = simulate_confirm_before_escalate(regime=regime, config=cfg)
        flat_any, confirm = rows
        assert confirm.fp_rate < flat_any.fp_rate * 0.15
        assert flat_any.recall - confirm.recall <= 0.06
        assert confirm.mean_cost_ms < 5 * COST_HEAVY_MS


def test_two_level_pr_hierarchy_budget_tradeoff() -> None:
    cfg = SimulationConfig(trials=2_000, seed=42)
    rows = simulate_two_level_pr_hierarchy(
        regime="disjunctive_cause",
        k_budgets=(2, 3, 5, None),
        n_files=8,
        config=cfg,
    )
    costs = [r.mean_cost_ms for r in rows]
    assert costs[0] < costs[1] < costs[2] < costs[3]
    assert rows[-1].recall >= rows[0].recall


def test_pareto_frontier_and_markdown_formatting() -> None:
    rows = run_all_topologies_benchmark(config=SimulationConfig(trials=400, seed=42))
    assert len({r.topology for r in rows}) == 6
    assert {r.regime for r in rows} == {"redundant_sensor", "disjunctive_cause"}

    for regime in ("redundant_sensor", "disjunctive_cause"):
        frontier = pareto_frontier(rows, regime=regime)
        assert len(frontier) >= 1
        assert not any(_is_dominated(c, o) for c in frontier for o in frontier if o is not c)

    table = format_benchmark_markdown(pareto_frontier(rows))
    assert "| Regime | Topology | Variant |" in table
    assert "redundant_sensor" in table
    assert "disjunctive_cause" in table


def test_pareto_frontier_does_not_dominate_across_regimes() -> None:
    rows = run_all_topologies_benchmark(config=SimulationConfig(trials=400, seed=42))
    unified = pareto_frontier(rows)
    per_regime_union = pareto_frontier(rows, regime="disjunctive_cause") + pareto_frontier(
        rows, regime="redundant_sensor"
    )
    assert unified == per_regime_union
