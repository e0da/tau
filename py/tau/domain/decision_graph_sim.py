"""Pure-domain Monte Carlo simulator for decision-graph composition and execution.

Zero IO, zero external dependencies, deterministic under a fixed seed.
Explores four empirical properties of 3-valued (pass | fail | abstain) decision graphs:
  1. Combinator error amplification (any, all, k-of-n, branch)
  2. Correlated leaf errors via a shared latent Gaussian factor model
  3. Short-circuit latency and human-escalation load under naive vs. cheapest-first ordering
  4. Finite-sample calibration overfitting and drift detector false-alarm / power curves
"""

from __future__ import annotations

import math
import random
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

Verdict = Literal["pass", "fail", "abstain"]

# Realistic per-leaf latency costs (milliseconds)
COST_DETERMINISTIC_MS: float = 1.0
COST_ONEJEV_MS: float = 300.0
COST_COLD_LLM_MS: float = 30_000.0
COST_HUMAN_MS: float = 3_600_000.0

_BRANCH_CHEAP_ARM_PROB: float = 0.80
_FALLBACK_DET_ABSTAIN: float = 0.50
_FALLBACK_ONEJEV_ABSTAIN: float = 0.18
_FALLBACK_LLM_ABSTAIN: float = 0.12
_OVERFIT_EPS: float = -1e-9


@dataclass(frozen=True, slots=True)
class LeafErrorProfile:
    fp: float
    fn: float
    abstain: float


@dataclass(frozen=True, slots=True)
class CombinatorSimResult:
    combinator: str
    n_leaves: int
    k: int | None
    precision: float
    recall: float
    coverage: float
    human_escalation_rate: float
    fp_rate: float
    fn_rate: float


@dataclass(frozen=True, slots=True)
class CorrelatedSimResult:
    rho: float
    topology: str
    precision: float
    recall: float
    fp_rate: float
    fn_rate: float
    human_escalation_rate: float


@dataclass(frozen=True, slots=True)
class LatencySimResult:
    topology: str
    ordering: str
    mean_ms: float
    p50_ms: float
    p95_ms: float
    human_escalation_rate: float


@dataclass(frozen=True, slots=True)
class CalibrationDriftResult:
    n: int
    mean_oos_gain: float
    overfit_rate: float
    drift_false_alarm_rate: float
    drift_detection_rate: float


@dataclass(slots=True)
class _ConfusionCounts:
    tp: int = 0
    fp: int = 0
    tn: int = 0
    fn: int = 0
    abstains: int = 0

    def record(self, verdict: Verdict, *, truth: bool) -> None:
        if verdict == "abstain":
            self.abstains += 1
        elif verdict == "pass":
            if truth:
                self.tp += 1
            else:
                self.fp += 1
        elif truth:
            self.fn += 1
        else:
            self.tn += 1

    def metrics(self, total: int) -> tuple[float, float, float, float, float, float]:
        precision = self.tp / (self.tp + self.fp) if (self.tp + self.fp) > 0 else 1.0
        recall = self.tp / (self.tp + self.fn) if (self.tp + self.fn) > 0 else 0.0
        coverage = (total - self.abstains) / total if total > 0 else 0.0
        human_rate = self.abstains / total if total > 0 else 0.0
        fp_rate = self.fp / (self.fp + self.tn) if (self.fp + self.tn) > 0 else 0.0
        fn_rate = self.fn / (self.fn + self.tp) if (self.fn + self.tp) > 0 else 0.0
        return precision, recall, coverage, human_rate, fp_rate, fn_rate


def _combine_all(verdicts: Sequence[Verdict]) -> Verdict:
    if any(v == "fail" for v in verdicts):
        return "fail"
    if any(v == "abstain" for v in verdicts):
        return "abstain"
    return "pass"


def _combine_any(verdicts: Sequence[Verdict]) -> Verdict:
    if any(v == "pass" for v in verdicts):
        return "pass"
    if any(v == "abstain" for v in verdicts):
        return "abstain"
    return "fail"


def _combine_k_of_n(verdicts: Sequence[Verdict], k: int) -> Verdict:
    passes = sum(1 for v in verdicts if v == "pass")
    abstains = sum(1 for v in verdicts if v == "abstain")
    if passes >= k:
        return "pass"
    if passes + abstains < k or len(verdicts) < k:
        return "fail"
    return "abstain"


def _eval_combinator(comb: str, leaves: Sequence[Verdict], k: int | None) -> Verdict:
    if comb == "any":
        verdict = _combine_any(leaves)
    elif comb == "all":
        verdict = _combine_all(leaves)
    elif comb == "k-of-n" and k is not None:
        verdict = _combine_k_of_n(leaves, k)
    else:
        gate = leaves[0]
        verdict = leaves[1] if gate == "pass" else (leaves[2] if gate == "fail" else "abstain")
    return verdict


def _sample_leaf(rng: random.Random, *, truth: bool, profile: LeafErrorProfile) -> Verdict:
    if rng.random() < profile.abstain:
        return "abstain"
    if truth:
        return "fail" if rng.random() < profile.fn else "pass"
    return "pass" if rng.random() < profile.fp else "fail"


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _inv_norm_approx(p: float) -> float:
    """Bisection inverse standard normal CDF for p in (0, 1)."""
    lo, hi = -8.0, 8.0
    for _ in range(40):
        mid = 0.5 * (lo + hi)
        if _norm_cdf(mid) < p:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def _percentile(sorted_vals: Sequence[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = min(len(sorted_vals) - 1, max(0, math.ceil(q * len(sorted_vals)) - 1))
    return sorted_vals[idx]


def simulate_combinator_amplification(
    *,
    trials: int = 2000,
    seed: int = 42,
    profile: LeafErrorProfile = LeafErrorProfile(fp=0.08, fn=0.10, abstain=0.05),
    prevalence: float = 0.5,
) -> list[CombinatorSimResult]:
    """Compare any, all, k-of-n, and branch across leaf counts."""
    rng = random.Random(seed)  # noqa: S311
    configs: list[tuple[str, int, int | None]] = [
        ("any", 1, None),
        ("any", 3, None),
        ("any", 5, None),
        ("all", 3, None),
        ("all", 5, None),
        ("k-of-n", 5, 2),
        ("k-of-n", 5, 3),
        ("branch", 3, None),
    ]
    results: list[CombinatorSimResult] = []
    for comb, n_leaves, k in configs:
        counts = _ConfusionCounts()
        for _ in range(trials):
            truth = rng.random() < prevalence
            leaves: list[Verdict] = [
                _sample_leaf(rng, truth=truth, profile=profile) for _ in range(n_leaves)
            ]
            counts.record(_eval_combinator(comb, leaves, k), truth=truth)

        precision, recall, coverage, human_rate, fp_rate, fn_rate = counts.metrics(trials)
        results.append(
            CombinatorSimResult(
                combinator=comb,
                n_leaves=n_leaves,
                k=k,
                precision=precision,
                recall=recall,
                coverage=coverage,
                human_escalation_rate=human_rate,
                fp_rate=fp_rate,
                fn_rate=fn_rate,
            )
        )
    return results


@dataclass(frozen=True, slots=True)
class _CorrelatedModel:
    rho: float
    z_fp: float
    z_fn: float
    abstain_rate: float

    def sample(self, rng: random.Random, *, truth: bool, shared_z: float) -> Verdict:
        if rng.random() < self.abstain_rate:
            return "abstain"
        latent = math.sqrt(self.rho) * shared_z + math.sqrt(1.0 - self.rho) * rng.gauss(0.0, 1.0)
        if truth:
            return "fail" if latent < self.z_fn else "pass"
        return "pass" if latent < self.z_fp else "fail"


def _eval_correlated_trial(
    rng: random.Random,
    *,
    topology: str,
    truth: bool,
    model: _CorrelatedModel,
    det_profile: LeafErrorProfile,
) -> Verdict:
    shared_z = rng.gauss(0.0, 1.0)
    if topology == "homogeneous_5_onejev_2of5":
        leaves: list[Verdict] = [
            model.sample(rng, truth=truth, shared_z=shared_z) for _ in range(5)
        ]
        return _combine_k_of_n(leaves, 2)
    det_v = _sample_leaf(rng, truth=truth, profile=det_profile)
    model_leaves: list[Verdict] = [
        model.sample(rng, truth=truth, shared_z=shared_z) for _ in range(4)
    ]
    combined: list[Verdict] = [det_v, _combine_k_of_n(model_leaves, 2)]
    return _combine_all(combined)


def simulate_correlated_errors(
    *,
    rhos: Sequence[float] = (0.0, 0.3, 0.6, 0.85),
    trials: int = 2000,
    seed: int = 42,
    onejev_profile: LeafErrorProfile = LeafErrorProfile(fp=0.12, fn=0.12, abstain=0.05),
    det_profile: LeafErrorProfile = LeafErrorProfile(fp=0.02, fn=0.05, abstain=0.0),
    prevalence: float = 0.5,
) -> list[CorrelatedSimResult]:
    """Sweep pairwise correlation rho for 5 homogeneous OneJev leaves vs. heterogeneous graph."""
    rng = random.Random(seed)  # noqa: S311
    z_fp = _inv_norm_approx(onejev_profile.fp)
    z_fn = _inv_norm_approx(onejev_profile.fn)
    results: list[CorrelatedSimResult] = []

    for rho in rhos:
        model = _CorrelatedModel(rho=rho, z_fp=z_fp, z_fn=z_fn, abstain_rate=onejev_profile.abstain)
        for topology in ("homogeneous_5_onejev_2of5", "heterogeneous_det_plus_4_onejev"):
            counts = _ConfusionCounts()
            for _ in range(trials):
                truth = rng.random() < prevalence
                verdict = _eval_correlated_trial(
                    rng, topology=topology, truth=truth, model=model, det_profile=det_profile
                )
                counts.record(verdict, truth=truth)

            precision, recall, _, human_rate, fp_rate, fn_rate = counts.metrics(trials)
            results.append(
                CorrelatedSimResult(
                    rho=rho,
                    topology=topology,
                    precision=precision,
                    recall=recall,
                    fp_rate=fp_rate,
                    fn_rate=fn_rate,
                    human_escalation_rate=human_rate,
                )
            )
    return results


def _summarize_latency(
    topology: str, ordering: str, latencies: list[float], escalations: int
) -> LatencySimResult:
    latencies.sort()
    n = len(latencies)
    return LatencySimResult(
        topology=topology,
        ordering=ordering,
        mean_ms=sum(latencies) / n,
        p50_ms=_percentile(latencies, 0.50),
        p95_ms=_percentile(latencies, 0.95),
        human_escalation_rate=escalations / n,
    )


def _run_sequence_trial(rng: random.Random, seq: Sequence[tuple[float, float]]) -> float:
    cost = 0.0
    for ms, p_fail in seq:
        cost += ms
        if rng.random() < p_fail:
            break
    return cost


def _sim_sequence_latency(rng: random.Random, trials: int) -> list[LatencySimResult]:
    stages = [
        (COST_DETERMINISTIC_MS, 0.35),
        (COST_ONEJEV_MS, 0.25),
        (COST_COLD_LLM_MS, 0.15),
    ]
    return [
        _summarize_latency(
            "sequence",
            ordering,
            [_run_sequence_trial(rng, seq) for _ in range(trials)],
            0,
        )
        for ordering, seq in (("naive", list(reversed(stages))), ("cheapest_first", stages))
    ]


def _sim_branch_latency(rng: random.Random, trials: int) -> list[LatencySimResult]:
    eager_cost = COST_DETERMINISTIC_MS + COST_ONEJEV_MS + COST_COLD_LLM_MS
    naive_latencies = [eager_cost for _ in range(trials)]
    lazy_latencies = [
        COST_DETERMINISTIC_MS
        + (COST_ONEJEV_MS if rng.random() < _BRANCH_CHEAP_ARM_PROB else COST_COLD_LLM_MS)
        for _ in range(trials)
    ]
    return [
        _summarize_latency("branch", "naive", naive_latencies, 0),
        _summarize_latency("branch", "cheapest_first", lazy_latencies, 0),
    ]


def _sample_fallback_trial(rng: random.Random, *, cheapest_first: bool) -> tuple[float, bool]:
    chain = (
        [
            (COST_DETERMINISTIC_MS, _FALLBACK_DET_ABSTAIN),
            (COST_ONEJEV_MS, _FALLBACK_ONEJEV_ABSTAIN),
            (COST_COLD_LLM_MS, _FALLBACK_LLM_ABSTAIN),
        ]
        if cheapest_first
        else [
            (COST_COLD_LLM_MS, _FALLBACK_LLM_ABSTAIN),
            (COST_ONEJEV_MS, _FALLBACK_ONEJEV_ABSTAIN),
            (COST_DETERMINISTIC_MS, _FALLBACK_DET_ABSTAIN),
        ]
    )
    cost = 0.0
    for ms, p_abstain in chain:
        cost += ms
        if rng.random() >= p_abstain:
            return cost, False
    return cost + COST_HUMAN_MS, True


def _sim_fallback_latency(rng: random.Random, trials: int) -> list[LatencySimResult]:
    out: list[LatencySimResult] = []
    for ordering, cheapest in (("naive", False), ("cheapest_first", True)):
        latencies: list[float] = []
        escalations = 0
        for _ in range(trials):
            cost, escalated = _sample_fallback_trial(rng, cheapest_first=cheapest)
            latencies.append(cost)
            escalations += int(escalated)
        out.append(_summarize_latency("fallback", ordering, latencies, escalations))
    return out


def simulate_short_circuit_latency(
    *,
    trials: int = 2000,
    seed: int = 42,
) -> list[LatencySimResult]:
    """Compare naive vs. cheapest-first ordering across sequence, branch, and fallback."""
    rng = random.Random(seed)  # noqa: S311
    return [
        *_sim_sequence_latency(rng, trials),
        *_sim_branch_latency(rng, trials),
        *_sim_fallback_latency(rng, trials),
    ]


def _sample_confidence_label(rng: random.Random) -> tuple[float, bool]:
    """Draw (confidence, is_correct) with smooth monotonic accuracy in confidence."""
    conf = rng.uniform(0.3, 0.99)
    p_correct = min(0.98, max(0.35, 0.20 + 0.85 * conf))
    return conf, rng.random() < p_correct


def _threshold_utility(samples: Sequence[tuple[float, bool]], threshold: float) -> float:
    """Utility: +1 correct accept, -2 wrong accept, -0.25 abstain."""
    total = 0.0
    for conf, ok in samples:
        if conf < threshold:
            total -= 0.25
        elif ok:
            total += 1.0
        else:
            total -= 2.0
    return total / len(samples)


def _two_prop_z_alarm(k1: int, n1: int, k2: int, n2: int, z_crit: float = 1.96) -> bool:
    p1 = k1 / n1
    p2 = k2 / n2
    pooled = (k1 + k2) / (n1 + n2)
    se = math.sqrt(max(1e-12, pooled * (1.0 - pooled) * (1.0 / n1 + 1.0 / n2)))
    return abs(p1 - p2) / se > z_crit


def simulate_calibration_and_drift(
    *,
    sample_sizes: Sequence[int] = (10, 20, 30, 50, 100),
    trials: int = 500,
    seed: int = 42,
    default_threshold: float = 0.65,
    base_rate: float = 0.20,
    true_shift: float = 0.20,
) -> list[CalibrationDriftResult]:
    """Simulate finite-sample threshold calibration overfitting and drift detector stability."""
    rng = random.Random(seed)  # noqa: S311
    grid = [0.40 + 0.05 * i for i in range(11)]
    oos_set = [_sample_confidence_label(rng) for _ in range(1000)]
    default_oos = _threshold_utility(oos_set, default_threshold)
    grid_oos = {t: _threshold_utility(oos_set, t) for t in grid}

    results: list[CalibrationDriftResult] = []
    for n in sample_sizes:
        gains: list[float] = []
        overfits = 0
        false_alarms = 0
        detections = 0

        for _ in range(trials):
            cal_samples = [_sample_confidence_label(rng) for _ in range(n)]
            best_t = max(grid, key=lambda t: _threshold_utility(cal_samples, t))
            gain = grid_oos[best_t] - default_oos
            gains.append(gain)
            if gain < _OVERFIT_EPS:
                overfits += 1

            b_null = sum(1 for _ in range(n) if rng.random() < base_rate)
            c_null = sum(1 for _ in range(n) if rng.random() < base_rate)
            if _two_prop_z_alarm(b_null, n, c_null, n):
                false_alarms += 1

            b_shift = sum(1 for _ in range(n) if rng.random() < base_rate)
            c_shift = sum(1 for _ in range(n) if rng.random() < (base_rate + true_shift))
            if _two_prop_z_alarm(b_shift, n, c_shift, n):
                detections += 1

        results.append(
            CalibrationDriftResult(
                n=n,
                mean_oos_gain=sum(gains) / trials,
                overfit_rate=overfits / trials,
                drift_false_alarm_rate=false_alarms / trials,
                drift_detection_rate=detections / trials,
            )
        )
    return results
