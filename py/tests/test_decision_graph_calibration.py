"""Unit tests for pure-domain conditional-cost threshold calibration (#601)."""

from __future__ import annotations

import pytest

from tau.domain.decision_graph import (
    CostWeights,
    ScoredOutcome,
    ThresholdDecisionSummary,
    evaluate_thresholds,
    fit_conditional_cost_thresholds,
    leave_one_group_out_calibration,
)


def test_cost_weights_validation() -> None:
    default_costs = CostWeights()
    assert default_costs == CostWeights(c_fn=10.0, c_fp=1.0, c_esc=2.0)
    assert CostWeights(c_fn=0.0, c_fp=0.0, c_esc=0.0).c_fn == 0.0

    with pytest.raises(ValueError, match="c_fn"):
        CostWeights(c_fn=-0.1)
    with pytest.raises(ValueError, match="c_fp"):
        CostWeights(c_fp=-1.0)
    with pytest.raises(ValueError, match="c_esc"):
        CostWeights(c_esc=-0.01)
    for bad in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValueError, match="c_fn"):
            CostWeights(c_fn=bad)
        with pytest.raises(ValueError, match="c_fp"):
            CostWeights(c_fp=bad)
        with pytest.raises(ValueError, match="c_esc"):
            CostWeights(c_esc=bad)


def test_scored_outcome_validation() -> None:
    assert ScoredOutcome(group_id="pr-1", score=0.0, actual_high=False).score == 0.0
    assert ScoredOutcome(group_id="pr-1", score=1.0, actual_high=True).score == 1.0

    with pytest.raises(ValueError, match="score"):
        ScoredOutcome(group_id="pr-1", score=-0.01, actual_high=False)
    with pytest.raises(ValueError, match="score"):
        ScoredOutcome(group_id="pr-1", score=1.01, actual_high=True)
    with pytest.raises(ValueError, match="score"):
        ScoredOutcome(group_id="pr-1", score=float("nan"), actual_high=True)


def test_evaluate_thresholds_validation_and_empty() -> None:
    with pytest.raises(ValueError, match="tau_low"):
        evaluate_thresholds([], -0.1, 0.5)
    with pytest.raises(ValueError, match="tau_high"):
        evaluate_thresholds([], 0.2, 1.1)
    with pytest.raises(ValueError, match="tau_low <= tau_high"):
        evaluate_thresholds([], 0.7, 0.3)
    with pytest.raises(ValueError, match="tau_low"):
        evaluate_thresholds([], float("nan"), 0.5)
    with pytest.raises(ValueError, match="tau_high"):
        evaluate_thresholds([], 0.5, float("nan"))

    summary = evaluate_thresholds([], 0.2, 0.8)
    assert summary == ThresholdDecisionSummary(
        tau_low=0.2,
        tau_high=0.8,
        n=0,
        fn=0,
        fp=0,
        esc=0,
        tp=0,
        tn=0,
        total_regret=0.0,
        mean_regret=0.0,
        coverage=0.0,
        selective_precision=None,
        selective_recall=None,
    )


def test_evaluate_thresholds_exact_regret_and_metrics() -> None:
    outcomes = [
        ScoredOutcome("g1", 0.1, False),  # tn (< 0.3)
        ScoredOutcome("g1", 0.2, True),  # fn (< 0.3)
        ScoredOutcome("g2", 0.3, False),  # esc (0.3 <= score < 0.7)
        ScoredOutcome("g2", 0.5, True),  # esc (0.3 <= score < 0.7)
        ScoredOutcome("g3", 0.7, True),  # tp (>= 0.7)
        ScoredOutcome("g3", 0.9, False),  # fp (>= 0.7)
    ]
    costs = CostWeights(c_fn=10.0, c_fp=1.5, c_esc=2.5)
    summary = evaluate_thresholds(outcomes, 0.3, 0.7, costs)

    assert summary.n == 6
    assert (summary.fn, summary.fp, summary.esc, summary.tp, summary.tn) == (1, 1, 2, 1, 1)
    assert summary.total_regret == pytest.approx(10.0 * 1 + 1.5 * 1 + 2.5 * 2)
    assert summary.mean_regret == pytest.approx(16.5 / 6)
    assert summary.coverage == pytest.approx(4 / 6)
    assert summary.selective_precision == pytest.approx(0.5)
    assert summary.selective_recall == pytest.approx(0.5)


def test_evaluate_thresholds_none_precision_and_recall() -> None:
    outcomes = [ScoredOutcome("g1", 0.5, False)]
    summary = evaluate_thresholds(outcomes, 0.2, 0.8)
    assert summary.esc == 1
    assert summary.coverage == 0.0
    assert summary.selective_precision is None
    assert summary.selective_recall is None


def test_evaluate_thresholds_score_one_always_maps_to_high() -> None:
    outcomes = [
        ScoredOutcome("g1", 1.0, True),
        ScoredOutcome("g2", 1.0, False),
    ]
    summary = evaluate_thresholds(outcomes, 0.0, 1.0)
    assert summary.tp == 1
    assert summary.fp == 1
    assert summary.esc == 0
    assert summary.tn == 0
    assert summary.fn == 0


def test_fit_conditional_cost_thresholds_empty() -> None:
    assert fit_conditional_cost_thresholds([]) == (0.0, 1.0)


def test_fit_high_c_fn_pushes_tau_low_down_and_abstains() -> None:
    outcomes = [
        ScoredOutcome("g1", 0.1, False),
        ScoredOutcome("g1", 0.2, False),
        ScoredOutcome("g2", 0.4, False),
        ScoredOutcome("g2", 0.4, True),
        ScoredOutcome("g3", 0.5, False),
        ScoredOutcome("g3", 0.5, True),
        ScoredOutcome("g4", 0.8, True),
        ScoredOutcome("g4", 0.9, True),
    ]
    tau_low, tau_high = fit_conditional_cost_thresholds(
        outcomes,
        CostWeights(c_fn=20.0, c_fp=10.0, c_esc=2.0),
    )
    assert tau_low == 0.4
    assert tau_high == 0.8
    summary = evaluate_thresholds(
        outcomes, tau_low, tau_high, CostWeights(c_fn=20.0, c_fp=10.0, c_esc=2.0)
    )
    assert summary.fn == 0
    assert summary.fp == 0
    assert summary.esc == 4


def test_fit_high_c_esc_collapses_deferral_band() -> None:
    outcomes = [
        ScoredOutcome("g1", 0.1, False),
        ScoredOutcome("g1", 0.4, False),
        ScoredOutcome("g2", 0.4, True),
        ScoredOutcome("g2", 0.9, True),
    ]
    tau_low, tau_high = fit_conditional_cost_thresholds(
        outcomes,
        CostWeights(c_fn=5.0, c_fp=1.0, c_esc=50.0),
    )
    assert tau_low == tau_high
    summary = evaluate_thresholds(
        outcomes, tau_low, tau_high, CostWeights(c_fn=5.0, c_fp=1.0, c_esc=50.0)
    )
    assert summary.esc == 0
    assert summary.coverage == 1.0


def test_leave_one_group_out_calibration_empty_and_single_group() -> None:
    empty = leave_one_group_out_calibration([])
    assert empty.tau_low == 0.0
    assert empty.tau_high == 1.0
    assert empty.n == 0

    single_group = [
        ScoredOutcome("pr-1", 0.2, False),
        ScoredOutcome("pr-1", 0.8, True),
    ]
    summary = leave_one_group_out_calibration(single_group)
    assert summary.tau_low == 0.0
    assert summary.tau_high == 1.0
    assert summary.esc == 2
    assert summary.coverage == 0.0


def test_leave_one_group_out_prevents_same_group_leakage() -> None:
    normal_groups = [
        ScoredOutcome("pr-1", 0.2, False),
        ScoredOutcome("pr-1", 0.8, True),
        ScoredOutcome("pr-2", 0.2, False),
        ScoredOutcome("pr-2", 0.8, True),
        ScoredOutcome("pr-3", 0.2, False),
        ScoredOutcome("pr-3", 0.8, True),
    ]
    # Inverted group: low score is actually high, high score is actually low.
    # Fitting on pr-inverted alone would flip thresholds, but LOGO must train only on normal_groups.
    inverted_group = [
        ScoredOutcome("pr-inverted", 0.2, True),
        ScoredOutcome("pr-inverted", 0.8, False),
    ]
    outcomes = normal_groups + inverted_group
    costs = CostWeights(c_fn=1.0, c_fp=1.0, c_esc=50.0)

    logo = leave_one_group_out_calibration(outcomes, costs)
    assert logo.n == len(outcomes)
    # Out-of-fold on pr-inverted must misclassify both items (1 FN + 1 FP), proving zero leakage.
    assert logo.fn == 1
    assert logo.fp == 1
    assert logo.tp == 3
    assert logo.tn == 3
    assert logo.esc == 0
    assert logo.total_regret == pytest.approx(2.0)
    assert logo.tau_low == 0.8
    assert logo.tau_high == 0.8


def test_target_base_rate_validation() -> None:
    for bad in (0.0, 1.0, -0.1, 1.5, float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValueError, match="target_base_rate"):
            evaluate_thresholds([], 0.2, 0.8, target_base_rate=bad)
        with pytest.raises(ValueError, match="target_base_rate"):
            fit_conditional_cost_thresholds([], target_base_rate=bad)
        with pytest.raises(ValueError, match="target_base_rate"):
            leave_one_group_out_calibration([], target_base_rate=bad)


def test_target_base_rate_matches_empirical_and_single_class_fallback() -> None:
    outcomes = [
        ScoredOutcome("g1", 0.1, False),
        ScoredOutcome("g1", 0.2, True),
        ScoredOutcome("g2", 0.4, False),
        ScoredOutcome("g2", 0.5, True),
        ScoredOutcome("g3", 0.8, True),
        ScoredOutcome("g3", 0.9, False),
    ]
    costs = CostWeights(c_fn=10.0, c_fp=1.5, c_esc=2.5)
    unweighted = evaluate_thresholds(outcomes, 0.3, 0.7, costs)
    matched = evaluate_thresholds(outcomes, 0.3, 0.7, costs, target_base_rate=0.5)
    assert matched == unweighted

    all_neg = [
        ScoredOutcome("g1", 0.1, False),
        ScoredOutcome("g2", 0.5, False),
        ScoredOutcome("g3", 0.9, False),
    ]
    assert evaluate_thresholds(all_neg, 0.3, 0.7, costs, target_base_rate=0.1) == (
        evaluate_thresholds(all_neg, 0.3, 0.7, costs)
    )

    all_pos = [
        ScoredOutcome("g1", 0.1, True),
        ScoredOutcome("g2", 0.5, True),
        ScoredOutcome("g3", 0.9, True),
    ]
    assert evaluate_thresholds(all_pos, 0.3, 0.7, costs, target_base_rate=0.1) == (
        evaluate_thresholds(all_pos, 0.3, 0.7, costs)
    )


def test_prior_shift_avoids_zero_threshold_collapse_on_stratified_data() -> None:
    # 50/50 stratified dataset (8 pos, 8 neg across 4 groups) where even the lowest score bin
    # contains a positive: under c_fn=10, c_fp=1, c_esc=2, empirical 50/50 prior makes flagging
    # everything (tau_low=0.0, tau_high=0.0) optimal, whereas target_base_rate=0.10 yields
    # selective non-trivial thresholds (tau_low > 0).
    outcomes = [
        ScoredOutcome("g1", 0.05, True),
        ScoredOutcome("g1", 0.05, False),
        ScoredOutcome("g1", 0.10, False),
        ScoredOutcome("g1", 0.90, True),
        ScoredOutcome("g2", 0.05, False),
        ScoredOutcome("g2", 0.10, False),
        ScoredOutcome("g2", 0.15, False),
        ScoredOutcome("g2", 0.90, True),
        ScoredOutcome("g3", 0.05, False),
        ScoredOutcome("g3", 0.10, False),
        ScoredOutcome("g3", 0.15, False),
        ScoredOutcome("g3", 0.90, True),
        ScoredOutcome("g4", 0.80, True),
        ScoredOutcome("g4", 0.85, True),
        ScoredOutcome("g4", 0.90, True),
        ScoredOutcome("g4", 0.95, True),
    ]
    costs = CostWeights(c_fn=10.0, c_fp=1.0, c_esc=2.0)

    raw_low, raw_high = fit_conditional_cost_thresholds(outcomes, costs)
    assert raw_low == 0.0
    assert raw_high == 0.0

    shifted_low, shifted_high = fit_conditional_cost_thresholds(
        outcomes, costs, target_base_rate=0.10
    )
    assert shifted_low > 0.0
    assert shifted_low <= shifted_high

    logo_raw = leave_one_group_out_calibration(outcomes, costs)
    logo_shifted = leave_one_group_out_calibration(outcomes, costs, target_base_rate=0.10)
    assert logo_raw.tau_low == 0.0
    assert logo_shifted.tau_low > 0.0
    assert logo_shifted.tn > 0
