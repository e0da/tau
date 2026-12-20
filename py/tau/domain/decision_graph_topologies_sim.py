"""Pure-domain Monte Carlo benchmark comparing 6 decision-graph topologies.

Zero IO, pure stdlib, deterministic under a fixed seed (``random.Random(seed)``).
Evaluates all 6 topologies head-to-head under BOTH ground-truth regimes:
  - ``redundant_sensor``: a single latent truth observed by all sensors/leaves.
  - ``disjunctive_cause``: orthogonal causes where overall truth is ``any(causes)``.

And scores every configuration with an explicit cost/regret objective:
  ``regret = cost_weight * mean_cost_ms + fn_penalty * fn_rate + fp_penalty * fp_rate``

Topologies:
  1. Redundant-sensor ensemble (1-of-5, 2-of-5, 3-of-5)
  2. Disjunctive checklist (``any`` over orthogonal causes, sweeping completeness & FP)
  3. Router-to-specialist DAG (coarse router -> specialist, with abstain union fallback)
  4. Asymmetric two-sided cascade (``tau_low < tau_high`` across cheap -> medium -> heavy -> human)
  5. Confirm-before-escalate diamond DAG (cheap ``any`` trigger -> verifier on triggered leaves)
  6. Two-level PR hierarchy (``map`` over PR files -> top-k budget aggregator: k=2, 3, 5, all)
"""

from __future__ import annotations

import math
import random
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

Regime = Literal["redundant_sensor", "disjunctive_cause"]
Verdict = Literal["pass", "fail", "abstain"]

COST_CHEAP_MS: float = 10.0
COST_ROUTER_MS: float = 20.0
COST_MEDIUM_MS: float = 300.0
COST_HEAVY_MS: float = 3_000.0
COST_HUMAN_MS: float = 60_000.0

DEFAULT_PREVALENCE: float = 0.25


@dataclass(frozen=True, slots=True)
class RegretObjective:
    cost_weight: float = 1e-5
    fn_penalty: float = 10.0
    fp_penalty: float = 1.0

    def score(self, *, mean_cost_ms: float, fn_rate: float, fp_rate: float) -> float:
        return (
            self.cost_weight * mean_cost_ms + self.fn_penalty * fn_rate + self.fp_penalty * fp_rate
        )


@dataclass(frozen=True, slots=True)
class SimulationConfig:
    trials: int = 2_000
    seed: int = 42
    prevalence: float = DEFAULT_PREVALENCE
    objective: RegretObjective = RegretObjective()


@dataclass(frozen=True, slots=True)
class CascadeThresholds:
    label: str
    tau_low: float
    tau_high: float


@dataclass(frozen=True, slots=True)
class TopologyBenchmarkRow:
    topology: str
    variant: str
    regime: Regime
    precision: float
    recall: float
    fp_rate: float
    fn_rate: float
    human_escalation_rate: float
    mean_cost_ms: float
    regret: float


@dataclass(slots=True)
class _Accumulator:
    tp: int = 0
    fp: int = 0
    tn: int = 0
    fn: int = 0
    escalations: int = 0
    total_cost_ms: float = 0.0
    trials: int = 0

    def record(
        self,
        verdict: Verdict,
        *,
        truth: bool,
        cost_ms: float,
        escalated: bool = False,
    ) -> None:
        self.trials += 1
        self.total_cost_ms += cost_ms
        if escalated or verdict == "abstain":
            self.escalations += 1
        if verdict == "pass":
            if truth:
                self.tp += 1
            else:
                self.fp += 1
        elif truth:
            self.fn += 1
        else:
            self.tn += 1

    def finalize(
        self,
        *,
        topology: str,
        variant: str,
        regime: Regime,
        objective: RegretObjective,
    ) -> TopologyBenchmarkRow:
        precision = self.tp / (self.tp + self.fp) if (self.tp + self.fp) > 0 else 1.0
        recall = self.tp / (self.tp + self.fn) if (self.tp + self.fn) > 0 else 0.0
        fp_rate = self.fp / (self.fp + self.tn) if (self.fp + self.tn) > 0 else 0.0
        fn_rate = self.fn / (self.fn + self.tp) if (self.fn + self.tp) > 0 else 0.0
        escalation_rate = self.escalations / self.trials if self.trials > 0 else 0.0
        mean_cost_ms = self.total_cost_ms / self.trials if self.trials > 0 else 0.0
        regret = objective.score(
            mean_cost_ms=mean_cost_ms,
            fn_rate=fn_rate,
            fp_rate=fp_rate,
        )
        return TopologyBenchmarkRow(
            topology=topology,
            variant=variant,
            regime=regime,
            precision=precision,
            recall=recall,
            fp_rate=fp_rate,
            fn_rate=fn_rate,
            human_escalation_rate=escalation_rate,
            mean_cost_ms=mean_cost_ms,
            regret=regret,
        )


def _make_rng(seed: int) -> random.Random:
    return random.Random(seed)  # noqa: S311


def _sample_ground_truth(
    rng: random.Random,
    *,
    regime: Regime,
    n_causes: int,
    prevalence: float,
) -> tuple[bool, tuple[bool, ...]]:
    """Sample overall truth and per-leaf local truth under the chosen regime."""
    if regime == "redundant_sensor":
        truth = rng.random() < prevalence
        return truth, (truth,) * n_causes
    per_cause_prob = 1.0 - (1.0 - prevalence) ** (1.0 / n_causes)
    causes = tuple(rng.random() < per_cause_prob for _ in range(n_causes))
    return any(causes), causes


def _sample_leaf(
    rng: random.Random,
    *,
    local_truth: bool,
    fp: float,
    fn: float,
    abstain: float = 0.0,
) -> Verdict:
    u = rng.random()
    if u < abstain:
        return "abstain"
    scaled = (u - abstain) / (1.0 - abstain) if abstain < 1.0 else 0.0
    if local_truth:
        return "fail" if scaled < fn else "pass"
    return "pass" if scaled < fp else "fail"


def _combine_k_of_n(verdicts: Sequence[Verdict], *, k: int) -> Verdict:
    passes = sum(1 for v in verdicts if v == "pass")
    if passes >= k:
        return "pass"
    abstains = sum(1 for v in verdicts if v == "abstain")
    if passes + abstains >= k:
        return "abstain"
    return "fail"


def _sigmoid(x: float) -> float:
    if x >= 0.0:
        z = math.exp(-x)
        return 1.0 / (1.0 + z)
    z = math.exp(x)
    return z / (1.0 + z)


def _sample_calibrated_score(
    rng: random.Random,
    *,
    truth: bool,
    mu_pos: float,
    mu_neg: float,
    sigma: float,
) -> float:
    mean = mu_pos if truth else mu_neg
    return _sigmoid(rng.gauss(mean, sigma))


# ---------------------------------------------------------------------------
# 1. Redundant-sensor ensemble (1-of-5, 2-of-5, 3-of-5)
# ---------------------------------------------------------------------------


def simulate_redundant_sensor_ensemble(
    *,
    regime: Regime,
    k_values: Sequence[int] = (1, 2, 3),
    n_leaves: int = 5,
    config: SimulationConfig | None = None,
) -> tuple[TopologyBenchmarkRow, ...]:
    cfg = config or SimulationConfig()
    leaf_fp, leaf_fn, leaf_abstain = 0.08, 0.12, 0.05
    results: list[TopologyBenchmarkRow] = []
    for k in k_values:
        rng = _make_rng(cfg.seed)
        acc = _Accumulator()
        for _ in range(cfg.trials):
            truth, leaf_truths = _sample_ground_truth(
                rng,
                regime=regime,
                n_causes=n_leaves,
                prevalence=cfg.prevalence,
            )
            verdicts: tuple[Verdict, ...] = tuple(
                _sample_leaf(
                    rng,
                    local_truth=lt,
                    fp=leaf_fp,
                    fn=leaf_fn,
                    abstain=leaf_abstain,
                )
                for lt in leaf_truths
            )
            combined = _combine_k_of_n(verdicts, k=k)
            cost_ms = n_leaves * COST_MEDIUM_MS
            escalated = combined == "abstain"
            if escalated:
                cost_ms += COST_HUMAN_MS
                combined = _sample_leaf(rng, local_truth=truth, fp=0.01, fn=0.01)
            acc.record(combined, truth=truth, cost_ms=cost_ms, escalated=escalated)
        results.append(
            acc.finalize(
                topology="1_redundant_ensemble",
                variant=f"{k}-of-{n_leaves}",
                regime=regime,
                objective=cfg.objective,
            )
        )
    return tuple(results)


# ---------------------------------------------------------------------------
# 2. Disjunctive checklist (any over orthogonal causes)
# ---------------------------------------------------------------------------


def _run_checklist_point(
    *,
    regime: Regime,
    completeness: float,
    leaf_fp: float,
    n_causes: int,
    cfg: SimulationConfig,
) -> TopologyBenchmarkRow:
    rng = _make_rng(cfg.seed)
    acc = _Accumulator()
    for _ in range(cfg.trials):
        truth, cause_truths = _sample_ground_truth(
            rng,
            regime=regime,
            n_causes=n_causes,
            prevalence=cfg.prevalence,
        )
        if regime == "redundant_sensor":
            covered = rng.random() < completeness
            effective_truths = cause_truths if covered else (False,) * n_causes
        else:
            effective_truths = tuple(ct and (rng.random() < completeness) for ct in cause_truths)
        verdicts: tuple[Verdict, ...] = tuple(
            _sample_leaf(rng, local_truth=et, fp=leaf_fp, fn=0.06) for et in effective_truths
        )
        combined = _combine_k_of_n(verdicts, k=1)
        acc.record(combined, truth=truth, cost_ms=n_causes * COST_MEDIUM_MS)
    return acc.finalize(
        topology="2_disjunctive_checklist",
        variant=f"cov={completeness:.2f},fp={leaf_fp:.2f}",
        regime=regime,
        objective=cfg.objective,
    )


def simulate_disjunctive_checklist(
    *,
    regime: Regime,
    completeness_values: Sequence[float] = (0.60, 0.80, 0.95, 1.00),
    per_leaf_fp_values: Sequence[float] = (0.02, 0.05),
    n_causes: int = 5,
    config: SimulationConfig | None = None,
) -> tuple[TopologyBenchmarkRow, ...]:
    cfg = config or SimulationConfig()
    return tuple(
        _run_checklist_point(
            regime=regime,
            completeness=completeness,
            leaf_fp=leaf_fp,
            n_causes=n_causes,
            cfg=cfg,
        )
        for completeness in completeness_values
        for leaf_fp in per_leaf_fp_values
    )


# ---------------------------------------------------------------------------
# 3. Router-to-specialist DAG
# ---------------------------------------------------------------------------


def _eval_router_trial(
    rng: random.Random,
    *,
    cause_truths: tuple[bool, ...],
    router_acc: float,
    router_abstain: float,
    fallback_on_abstain: bool,
) -> tuple[Verdict, float]:
    n_categories = len(cause_truths)
    specialist_fp, specialist_fn = 0.03, 0.06
    if rng.random() < router_abstain:
        if not fallback_on_abstain:
            return "fail", COST_ROUTER_MS
        verdicts: tuple[Verdict, ...] = tuple(
            _sample_leaf(rng, local_truth=ct, fp=specialist_fp, fn=specialist_fn)
            for ct in cause_truths
        )
        return _combine_k_of_n(verdicts, k=1), COST_ROUTER_MS + n_categories * COST_MEDIUM_MS

    active_indices = [i for i, ct in enumerate(cause_truths) if ct]
    if active_indices:
        true_cat = active_indices[0]
        if rng.random() < router_acc or n_categories <= 1:
            chosen = true_cat
        else:
            chosen = rng.choice([i for i in range(n_categories) if i != true_cat])
    else:
        chosen = rng.randrange(n_categories)
    verdict = _sample_leaf(
        rng,
        local_truth=cause_truths[chosen],
        fp=specialist_fp,
        fn=specialist_fn,
    )
    return verdict, COST_ROUTER_MS + COST_MEDIUM_MS


def simulate_router_specialist_dag(
    *,
    regime: Regime,
    router_accuracies: Sequence[float] = (0.75, 0.85, 0.95),
    fallback_on_abstain: bool = True,
    n_categories: int = 5,
    config: SimulationConfig | None = None,
) -> tuple[TopologyBenchmarkRow, ...]:
    cfg = config or SimulationConfig()
    mode_tag = "fallback_union" if fallback_on_abstain else "no_fallback"
    results: list[TopologyBenchmarkRow] = []
    for router_acc in router_accuracies:
        rng = _make_rng(cfg.seed)
        acc = _Accumulator()
        for _ in range(cfg.trials):
            truth, cause_truths = _sample_ground_truth(
                rng,
                regime=regime,
                n_causes=n_categories,
                prevalence=cfg.prevalence,
            )
            verdict, cost_ms = _eval_router_trial(
                rng,
                cause_truths=cause_truths,
                router_acc=router_acc,
                router_abstain=0.12,
                fallback_on_abstain=fallback_on_abstain,
            )
            acc.record(verdict, truth=truth, cost_ms=cost_ms)
        results.append(
            acc.finalize(
                topology="3_router_specialist",
                variant=f"acc={router_acc:.2f},{mode_tag}",
                regime=regime,
                objective=cfg.objective,
            )
        )
    return tuple(results)


# ---------------------------------------------------------------------------
# 4. Asymmetric two-sided cascade (cheap -> medium -> heavy -> human)
# ---------------------------------------------------------------------------


DEFAULT_CASCADE_CONFIGS: tuple[CascadeThresholds, ...] = (
    CascadeThresholds(label="symmetric(0.35,0.65)", tau_low=0.35, tau_high=0.65),
    CascadeThresholds(label="asymmetric(0.15,0.65)", tau_low=0.15, tau_high=0.65),
    CascadeThresholds(label="asymmetric(0.10,0.75)", tau_low=0.10, tau_high=0.75),
)


def _eval_cascade_trial(
    rng: random.Random,
    *,
    truth: bool,
    stages: Sequence[tuple[float, float, float, float]],
    thresholds: CascadeThresholds,
) -> tuple[Verdict, float, bool]:
    cost_ms = 0.0
    for stage_cost, mu_pos, mu_neg, sigma in stages:
        cost_ms += stage_cost
        score = _sample_calibrated_score(
            rng,
            truth=truth,
            mu_pos=mu_pos,
            mu_neg=mu_neg,
            sigma=sigma,
        )
        if score <= thresholds.tau_low:
            return "fail", cost_ms, False
        if score >= thresholds.tau_high:
            return "pass", cost_ms, False
    cost_ms += COST_HUMAN_MS
    verdict = _sample_leaf(rng, local_truth=truth, fp=0.01, fn=0.01)
    return verdict, cost_ms, True


def simulate_asymmetric_cascade(
    *,
    regime: Regime,
    thresholds_list: Sequence[CascadeThresholds] = DEFAULT_CASCADE_CONFIGS,
    n_causes: int = 5,
    config: SimulationConfig | None = None,
) -> tuple[TopologyBenchmarkRow, ...]:
    cfg = config or SimulationConfig()
    # Scalar-score attenuation simplification for disjunctive_cause (single-score cascade).
    atten = 1.0 if regime == "redundant_sensor" else 0.85
    stages: tuple[tuple[float, float, float, float], ...] = (
        (COST_CHEAP_MS, 1.2 * atten, -1.2 * atten, 1.2),
        (COST_MEDIUM_MS, 2.0 * atten, -2.0 * atten, 1.0),
        (COST_HEAVY_MS, 3.0 * atten, -3.0 * atten, 0.8),
    )
    results: list[TopologyBenchmarkRow] = []
    for thresholds in thresholds_list:
        rng = _make_rng(cfg.seed)
        acc = _Accumulator()
        for _ in range(cfg.trials):
            truth, _ = _sample_ground_truth(
                rng,
                regime=regime,
                n_causes=n_causes,
                prevalence=cfg.prevalence,
            )
            verdict, cost_ms, escalated = _eval_cascade_trial(
                rng,
                truth=truth,
                stages=stages,
                thresholds=thresholds,
            )
            acc.record(verdict, truth=truth, cost_ms=cost_ms, escalated=escalated)
        results.append(
            acc.finalize(
                topology="4_asymmetric_cascade",
                variant=thresholds.label,
                regime=regime,
                objective=cfg.objective,
            )
        )
    return tuple(results)


# ---------------------------------------------------------------------------
# 5. Confirm-before-escalate diamond DAG
# ---------------------------------------------------------------------------


def simulate_confirm_before_escalate(
    *,
    regime: Regime,
    n_leaves: int = 5,
    config: SimulationConfig | None = None,
) -> tuple[TopologyBenchmarkRow, ...]:
    cfg = config or SimulationConfig()
    trigger_fp, trigger_fn = 0.10, 0.05
    verifier_fp, verifier_fn = 0.015, 0.02
    results: list[TopologyBenchmarkRow] = []

    for mode in ("flat_any_baseline", "confirm_triggered_only"):
        rng = _make_rng(cfg.seed)
        acc = _Accumulator()
        for _ in range(cfg.trials):
            truth, leaf_truths = _sample_ground_truth(
                rng,
                regime=regime,
                n_causes=n_leaves,
                prevalence=cfg.prevalence,
            )
            triggers = tuple(
                _sample_leaf(rng, local_truth=lt, fp=trigger_fp, fn=trigger_fn)
                for lt in leaf_truths
            )
            cost_ms = n_leaves * COST_CHEAP_MS
            triggered_indices = [i for i, v in enumerate(triggers) if v == "pass"]

            if mode == "flat_any_baseline":
                verdict: Verdict = "pass" if triggered_indices else "fail"
            elif not triggered_indices:
                verdict = "fail"
            else:
                confirmations: tuple[Verdict, ...] = tuple(
                    _sample_leaf(
                        rng,
                        local_truth=leaf_truths[i],
                        fp=verifier_fp,
                        fn=verifier_fn,
                    )
                    for i in triggered_indices
                )
                cost_ms += len(triggered_indices) * COST_HEAVY_MS
                verdict = _combine_k_of_n(confirmations, k=1)

            acc.record(verdict, truth=truth, cost_ms=cost_ms)
        results.append(
            acc.finalize(
                topology="5_confirm_diamond",
                variant=mode,
                regime=regime,
                objective=cfg.objective,
            )
        )
    return tuple(results)


# ---------------------------------------------------------------------------
# 6. Two-level PR hierarchy (map over files -> top-k budget aggregator)
# ---------------------------------------------------------------------------


def simulate_two_level_pr_hierarchy(
    *,
    regime: Regime,
    k_budgets: Sequence[int | None] = (2, 3, 5, None),
    n_files: int = 8,
    config: SimulationConfig | None = None,
) -> tuple[TopologyBenchmarkRow, ...]:
    cfg = config or SimulationConfig()
    analyzer_fp, analyzer_fn = 0.02, 0.05
    results: list[TopologyBenchmarkRow] = []

    for k in k_budgets:
        effective_k = n_files if k is None else min(k, n_files)
        variant = "top-all" if k is None else f"top-{k}"
        rng = _make_rng(cfg.seed)
        acc = _Accumulator()
        for _ in range(cfg.trials):
            truth, file_truths = _sample_ground_truth(
                rng,
                regime=regime,
                n_causes=n_files,
                prevalence=cfg.prevalence,
            )
            triage_scores = [
                (
                    _sample_calibrated_score(
                        rng,
                        truth=ft,
                        mu_pos=1.6,
                        mu_neg=-1.6,
                        sigma=1.1,
                    ),
                    idx,
                )
                for idx, ft in enumerate(file_truths)
            ]
            triage_scores.sort(key=lambda pair: pair[0], reverse=True)
            selected_indices = [idx for _, idx in triage_scores[:effective_k]]

            verdicts: tuple[Verdict, ...] = tuple(
                _sample_leaf(
                    rng,
                    local_truth=file_truths[idx],
                    fp=analyzer_fp,
                    fn=analyzer_fn,
                )
                for idx in selected_indices
            )
            combined = _combine_k_of_n(verdicts, k=1)
            cost_ms = n_files * COST_CHEAP_MS + len(selected_indices) * COST_MEDIUM_MS
            acc.record(combined, truth=truth, cost_ms=cost_ms)
        results.append(
            acc.finalize(
                topology="6_two_level_pr_hierarchy",
                variant=variant,
                regime=regime,
                objective=cfg.objective,
            )
        )
    return tuple(results)


# ---------------------------------------------------------------------------
# Unified benchmark runner & Pareto frontier
# ---------------------------------------------------------------------------


def run_all_topologies_benchmark(
    *,
    config: SimulationConfig | None = None,
) -> tuple[TopologyBenchmarkRow, ...]:
    cfg = config or SimulationConfig()
    rows: list[TopologyBenchmarkRow] = []
    for regime in ("redundant_sensor", "disjunctive_cause"):
        rows.extend(simulate_redundant_sensor_ensemble(regime=regime, config=cfg))
        rows.extend(simulate_disjunctive_checklist(regime=regime, config=cfg))
        rows.extend(simulate_router_specialist_dag(regime=regime, config=cfg))
        rows.extend(simulate_asymmetric_cascade(regime=regime, config=cfg))
        rows.extend(simulate_confirm_before_escalate(regime=regime, config=cfg))
        rows.extend(simulate_two_level_pr_hierarchy(regime=regime, config=cfg))
    return tuple(rows)


def _dominates(other: TopologyBenchmarkRow, candidate: TopologyBenchmarkRow) -> bool:
    no_worse = (
        other.mean_cost_ms <= candidate.mean_cost_ms
        and other.fn_rate <= candidate.fn_rate
        and other.fp_rate <= candidate.fp_rate
    )
    strictly_better = (
        other.mean_cost_ms < candidate.mean_cost_ms
        or other.fn_rate < candidate.fn_rate
        or other.fp_rate < candidate.fp_rate
    )
    return no_worse and strictly_better


def pareto_frontier(
    rows: Sequence[TopologyBenchmarkRow],
    *,
    regime: Regime | None = None,
) -> tuple[TopologyBenchmarkRow, ...]:
    """Return non-dominated rows minimizing (mean_cost_ms, fn_rate, fp_rate)."""
    filtered = [r for r in rows if regime is None or r.regime == regime]
    frontier = [
        candidate
        for candidate in filtered
        if not any(
            _dominates(other, candidate)
            for other in filtered
            if other is not candidate and other.regime == candidate.regime
        )
    ]
    frontier.sort(key=lambda r: (r.regime, r.regret, r.mean_cost_ms))
    return tuple(frontier)


def format_benchmark_markdown(rows: Sequence[TopologyBenchmarkRow]) -> str:
    header = (
        "| Regime | Topology | Variant | Prec | Recall | FP | FN | Esc | Cost (ms) | Regret |\n"
        "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"
    )
    lines = [header]
    for r in rows:
        lines.append(
            f"| {r.regime} | {r.topology} | {r.variant} "
            f"| {r.precision:.3f} | {r.recall:.3f} | {r.fp_rate:.3f} | {r.fn_rate:.3f} "
            f"| {r.human_escalation_rate:.3f} | {r.mean_cost_ms:.1f} | {r.regret:.3f} |"
        )
    return "\n".join(lines)
