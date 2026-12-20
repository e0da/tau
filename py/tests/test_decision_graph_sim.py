from __future__ import annotations

from tau.domain.decision_graph_sim import (
    simulate_calibration_and_drift,
    simulate_combinator_amplification,
    simulate_correlated_errors,
    simulate_short_circuit_latency,
)


def test_combinator_amplification_deterministic_and_monotonic() -> None:
    run1 = simulate_combinator_amplification(trials=1000, seed=42)
    run2 = simulate_combinator_amplification(trials=1000, seed=42)
    assert run1 == run2

    any_by_n = {r.n_leaves: r for r in run1 if r.combinator == "any"}
    assert any_by_n[1].fp_rate < any_by_n[3].fp_rate < any_by_n[5].fp_rate

    all_by_n = {r.n_leaves: r for r in run1 if r.combinator == "all"}
    assert all_by_n[3].human_escalation_rate < all_by_n[5].human_escalation_rate


def test_correlated_errors_heterogeneous_reduces_fp_at_high_rho() -> None:
    res = simulate_correlated_errors(trials=1000, seed=42)
    by_key = {(r.rho, r.topology): r for r in res}
    high_hom = by_key[(0.85, "homogeneous_5_onejev_2of5")]
    high_het = by_key[(0.85, "heterogeneous_det_plus_4_onejev")]
    assert high_het.fp_rate < high_hom.fp_rate


def test_short_circuit_cheapest_first_reduces_mean_latency() -> None:
    res = simulate_short_circuit_latency(trials=1000, seed=42)
    by_key = {(r.topology, r.ordering): r for r in res}
    for topo in ("sequence", "branch", "fallback"):
        assert by_key[(topo, "cheapest_first")].mean_ms < by_key[(topo, "naive")].mean_ms


def test_calibration_and_drift_bounds() -> None:
    res = simulate_calibration_and_drift(trials=300, seed=42)
    by_n = {r.n: r for r in res}
    # Null false-alarm rate stays bounded near nominal alpha=0.05 (allow Monte Carlo slack)
    for r in res:
        assert r.drift_false_alarm_rate < 0.12
    # Larger n improves true-shift detection power
    assert by_n[100].drift_detection_rate > by_n[10].drift_detection_rate
