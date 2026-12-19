"""Pure 3-valued Strong Kleene (K_3) decision graph composition engine (#601).

Implements the formal model in docs/models/decision-graph/decision_graph.qnt:
  - 3-valued verdict domain: ``pass | fail | abstain`` (fail < abstain < pass)
  - #598-grounded leaf metadata keeping ``confidence`` (concentration, NOT P(correct))
    separate from ``max_prob`` (max(probabilities) for Brier/ECE)
  - All 7 combinators: all, any, k_of_n, sequence, branch, map, fallback
  - Worked examples: ``tau pr ready`` (5-condition all) and ``risk`` decomposition
  - Strangler-fig shadow differential-testing runner (``run_shadow``)
"""

from __future__ import annotations

import math
import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Literal

Verdict = Literal["pass", "fail", "abstain"]
LeafKind = Literal["system_one", "deterministic", "heuristic", "human"]
ReducerKind = Literal["all", "any", "k_of_n"]
RiskLabel = Literal["low", "high", "human_review"]

PASS: Verdict = "pass"  # noqa: S105
FAIL: Verdict = "fail"
ABSTAIN: Verdict = "abstain"
VERDICTS: frozenset[Verdict] = frozenset({PASS, FAIL, ABSTAIN})
LEAF_KINDS: frozenset[LeafKind] = frozenset({"system_one", "deterministic", "heuristic", "human"})
MAX_DEPTH: int = 4


def verdict_rank(verdict: Verdict) -> int:
    """Monotonicity order: fail (0) < abstain (1) < pass (2)."""
    if verdict == FAIL:
        return 0
    if verdict == ABSTAIN:
        return 1
    if verdict == PASS:
        return 2
    raise ValueError(f"Unknown verdict: {verdict!r}")


def _validate_unit_interval(name: str, value: float) -> None:
    if not (0.0 <= value <= 1.0):
        raise ValueError(f"{name} must be in [0, 1], got {value}")


@dataclass(frozen=True, slots=True)
class LeafResult:
    """Evaluated decision leaf with #598-grounded confidence and max_prob metadata."""

    name: str
    kind: LeafKind
    verdict: Verdict
    confidence: float
    max_prob: float
    min_confidence: float
    cost: float = 1.0
    evidence: str = ""

    def __post_init__(self) -> None:
        if self.kind not in LEAF_KINDS:
            raise ValueError(f"Invalid leaf kind: {self.kind!r}")
        if self.verdict not in VERDICTS:
            raise ValueError(f"Invalid verdict: {self.verdict!r}")
        _validate_unit_interval("confidence", self.confidence)
        _validate_unit_interval("max_prob", self.max_prob)
        _validate_unit_interval("min_confidence", self.min_confidence)
        if self.cost < 0.0:
            raise ValueError(f"cost must be >= 0, got {self.cost}")
        if self.kind == "human" and self.verdict == ABSTAIN:
            raise ValueError("human leaf must resolve to 'pass' or 'fail', never 'abstain'")
        if (
            self.kind == "system_one"
            and self.confidence < self.min_confidence
            and self.verdict != ABSTAIN
        ):
            raise ValueError("system_one leaf with confidence < min_confidence must emit 'abstain'")


def evaluate_leaf(  # noqa: PLR0913
    *,
    name: str,
    kind: LeafKind,
    raw_verdict: Verdict,
    confidence: float = 1.0,
    max_prob: float = 1.0,
    min_confidence: float = 0.6,
    cost: float = 1.0,
    evidence: str = "",
) -> LeafResult:
    """Evaluate a decision leaf enforcing #598 abstention and human-terminal invariants."""
    if kind == "human":
        if raw_verdict == ABSTAIN:
            raise ValueError("human leaf cannot abstain")
        verdict: Verdict = raw_verdict
    elif kind == "system_one" and confidence < min_confidence:
        verdict = ABSTAIN
    else:
        verdict = raw_verdict
    return LeafResult(
        name=name,
        kind=kind,
        verdict=verdict,
        confidence=confidence,
        max_prob=max_prob,
        min_confidence=min_confidence,
        cost=cost,
        evidence=evidence,
    )


def eval_all(verdicts: Sequence[Verdict]) -> Verdict:
    """Strong Kleene K_3 conjunction: fail dominates, then abstain, else pass."""
    has_abstain = False
    for v in verdicts:
        if v == FAIL:
            return FAIL
        if v == ABSTAIN:
            has_abstain = True
        elif v != PASS:
            raise ValueError(f"Unknown verdict: {v!r}")
    return ABSTAIN if has_abstain else PASS


def eval_any(verdicts: Sequence[Verdict]) -> Verdict:
    """Strong Kleene K_3 disjunction: pass dominates, then abstain, else fail."""
    has_abstain = False
    for v in verdicts:
        if v == PASS:
            return PASS
        if v == ABSTAIN:
            has_abstain = True
        elif v != FAIL:
            raise ValueError(f"Unknown verdict: {v!r}")
    return ABSTAIN if has_abstain else FAIL


def eval_k_of_n(k: int, verdicts: Sequence[Verdict]) -> Verdict:
    """Strong Kleene K_3 threshold combinator (1 <= k <= n)."""
    n = len(verdicts)
    if k < 1 or k > n:
        raise ValueError(f"k must satisfy 1 <= k <= len(verdicts) ({n}), got k={k}")
    passes = 0
    abstains = 0
    for v in verdicts:
        if v == PASS:
            passes += 1
        elif v == ABSTAIN:
            abstains += 1
        elif v != FAIL:
            raise ValueError(f"Unknown verdict: {v!r}")
    if passes >= k:
        return PASS
    if passes + abstains < k:
        return FAIL
    return ABSTAIN


@dataclass(frozen=True, slots=True)
class SequenceStep:
    """Lazy step in a short-circuiting sequence."""

    name: str
    cost: float
    evaluator: Callable[[], Verdict]


@dataclass(frozen=True, slots=True)
class SequenceOutcome:
    """Result of short-circuiting sequence evaluation."""

    verdict: Verdict
    total_cost: float
    evaluated_count: int


def eval_sequence(steps: Sequence[SequenceStep]) -> SequenceOutcome:
    """Evaluate steps left-to-right, short-circuiting on the first fail."""
    acc: Verdict = PASS
    total_cost = 0.0
    evaluated = 0
    for step in steps:
        v = step.evaluator()
        if v not in VERDICTS:
            raise ValueError(f"Unknown verdict: {v!r}")
        total_cost += step.cost
        evaluated += 1
        if v == FAIL:
            return SequenceOutcome(verdict=FAIL, total_cost=total_cost, evaluated_count=evaluated)
        if v == ABSTAIN:
            acc = ABSTAIN
    return SequenceOutcome(verdict=acc, total_cost=total_cost, evaluated_count=evaluated)


def eval_branch(
    *,
    declared_nodes: frozenset[str],
    target: str,
    evaluator: Callable[[str], Verdict],
    depth: int = 1,
    max_depth: int = MAX_DEPTH,
) -> Verdict:
    """Selective-functor branch: target must belong to statically declared_nodes."""
    if depth > max_depth:
        raise ValueError(f"branch depth {depth} exceeds max_depth {max_depth}")
    if target not in declared_nodes:
        raise ValueError(
            f"branch target {target!r} is not in declared_nodes {sorted(declared_nodes)}"
        )
    verdict = evaluator(target)
    if verdict not in VERDICTS:
        raise ValueError(f"Unknown verdict: {verdict!r}")
    return verdict


def eval_map[T](
    items: Sequence[T],
    evaluator: Callable[[T], Verdict],
    *,
    reducer: ReducerKind = "all",
    k: int = 1,
) -> Verdict:
    """Evaluate each item independently and reduce with all, any, or k_of_n."""
    verdicts: list[Verdict] = [evaluator(item) for item in items]
    if reducer == "all":
        return eval_all(verdicts)
    if reducer == "any":
        return eval_any(verdicts)
    if reducer == "k_of_n":
        return eval_k_of_n(k, verdicts)
    raise ValueError(f"Unknown reducer: {reducer!r}")


@dataclass(frozen=True, slots=True)
class FallbackOutcome:
    """Result of escalating abstain through resolvers ending in a human terminal."""

    verdict: Verdict
    resolved_by: str
    depth: int


def eval_fallback(
    resolvers: Sequence[tuple[str, Callable[[], Verdict]]],
    *,
    max_depth: int = MAX_DEPTH,
) -> FallbackOutcome:
    """Escalate abstain through ordered resolvers; final verdict must be pass or fail."""
    if not resolvers:
        raise ValueError("fallback requires at least one resolver")
    if len(resolvers) > max_depth:
        raise ValueError(f"fallback chain length {len(resolvers)} exceeds max_depth {max_depth}")
    for idx, (name, fn) in enumerate(resolvers, start=1):
        verdict = fn()
        if verdict not in VERDICTS:
            raise ValueError(f"Unknown verdict: {verdict!r}")
        if verdict != ABSTAIN:
            return FallbackOutcome(verdict=verdict, resolved_by=name, depth=idx)
    raise ValueError("fallback chain exhausted without a non-abstaining terminal (human) decision")


def evaluate_pr_ready(
    *,
    ci_green: Verdict,
    approved: Verdict,
    no_unresolved_threads: Verdict,
    carried_approval_patch_id: Verdict,
    not_draft: Verdict,
) -> Verdict:
    """Worked example 1: 5-condition ``tau pr ready`` all sign-off graph."""
    return eval_all(
        (
            ci_green,
            approved,
            no_unresolved_threads,
            carried_approval_patch_id,
            not_draft,
        )
    )


@dataclass(frozen=True, slots=True)
class RiskDecision:
    """Worked example 2: decomposed risk decision graph outcome."""

    combined_verdict: Verdict
    final_verdict: Verdict
    risk_label: RiskLabel
    resolved_by: Literal["combiner", "human_review"]


def evaluate_risk_decomposition(
    *,
    touches_accounting: Verdict,
    touches_auth: Verdict,
    touches_data_migration: Verdict,
    touches_public_api: Verdict,
    missing_tests: Verdict,
    human_verdict: Verdict | None = None,
) -> RiskDecision:
    """Worked example 2: 5 atomic risk leaves -> any(risk) -> high/low, fallback human_review.

    Each leaf encodes whether that risk factor is present:
      - ``pass``: risk factor is present (``yes``) -> triggers ``high`` risk
      - ``fail``: risk factor is absent (``no``)
      - ``abstain``: below per-question ``min_confidence``
    """
    combined = eval_any(
        (
            touches_accounting,
            touches_auth,
            touches_data_migration,
            touches_public_api,
            missing_tests,
        )
    )
    if combined == PASS:
        return RiskDecision(
            combined_verdict=combined,
            final_verdict=PASS,
            risk_label="high",
            resolved_by="combiner",
        )
    if combined == FAIL:
        return RiskDecision(
            combined_verdict=combined,
            final_verdict=FAIL,
            risk_label="low",
            resolved_by="combiner",
        )
    if human_verdict is None:
        return RiskDecision(
            combined_verdict=ABSTAIN,
            final_verdict=ABSTAIN,
            risk_label="human_review",
            resolved_by="human_review",
        )
    if human_verdict not in (PASS, FAIL):
        raise ValueError("human_review terminal must resolve to 'pass' (high) or 'fail' (low)")
    return RiskDecision(
        combined_verdict=ABSTAIN,
        final_verdict=human_verdict,
        risk_label="high" if human_verdict == PASS else "low",
        resolved_by="human_review",
    )


@dataclass(frozen=True, slots=True)
class ShadowDisagreement:
    """Reproducible disagreement recorded during strangler-fig shadow testing."""

    case_id: str
    legacy_verdict: Verdict
    shadow_verdict: Verdict


@dataclass(frozen=True, slots=True)
class ShadowResult:
    """Outcome of one shadow differential-testing execution."""

    case_id: str
    live_verdict: Verdict
    shadow_verdict: Verdict
    agreed: bool
    reproducible_disagreement: ShadowDisagreement | None


def run_shadow(
    *,
    case_id: str,
    legacy_fn: Callable[[], Verdict],
    graph_fn: Callable[[], Verdict],
    verify_reproducible: bool = True,
) -> ShadowResult:
    """Run decision graph in shadow while legacy_fn remains authoritative.

    Non-reproducible disagreements are excluded as findings per REQ-6.
    """
    legacy_verdict = legacy_fn()
    shadow_verdict = graph_fn()
    if legacy_verdict == shadow_verdict:
        return ShadowResult(
            case_id=case_id,
            live_verdict=legacy_verdict,
            shadow_verdict=shadow_verdict,
            agreed=True,
            reproducible_disagreement=None,
        )
    finding: ShadowDisagreement | None = None
    if not verify_reproducible or (legacy_fn() == legacy_verdict and graph_fn() == shadow_verdict):
        finding = ShadowDisagreement(
            case_id=case_id,
            legacy_verdict=legacy_verdict,
            shadow_verdict=shadow_verdict,
        )
    return ShadowResult(
        case_id=case_id,
        live_verdict=legacy_verdict,
        shadow_verdict=shadow_verdict,
        agreed=False,
        reproducible_disagreement=finding,
    )


BinaryRiskLabel = Literal["low", "high", "abstain"]


def collapse_risk_to_binary(label: str) -> BinaryRiskLabel:
    """Collapse 4-class baseline risk (low/moderate/high/critical) to binary low/high."""
    normalized = label.strip().lower()
    if normalized in ("low", "moderate", "0", "1"):
        return "low"
    if normalized in ("high", "critical", "2", "3"):
        return "high"
    if normalized in ("abstain", "human_review"):
        return "abstain"
    raise ValueError(f"Unknown risk label: {label!r}")


@dataclass(frozen=True, slots=True)
class McNemarResult:
    """Exact two-sided paired McNemar test result."""

    n: int
    both_true: int
    baseline_only: int
    candidate_only: int
    both_false: int
    p_value: float


def exact_mcnemar_pvalue(baseline_only: int, candidate_only: int) -> float:
    """Exact two-sided McNemar p-value via binomial tail sum (zero external deps)."""
    if baseline_only < 0 or candidate_only < 0:
        raise ValueError("Discordant counts must be non-negative")
    discordant = baseline_only + candidate_only
    if discordant == 0:
        return 1.0
    k = min(baseline_only, candidate_only)
    tail = sum(math.comb(discordant, i) for i in range(k + 1)) / (2**discordant)
    return min(1.0, 2.0 * tail)


def paired_exact_mcnemar(
    baseline: Sequence[bool],
    candidate: Sequence[bool],
) -> McNemarResult:
    """Run exact two-sided McNemar test on paired boolean indicators."""
    if len(baseline) != len(candidate):
        raise ValueError(f"Length mismatch: baseline={len(baseline)} vs candidate={len(candidate)}")
    both_true = 0
    baseline_only = 0
    candidate_only = 0
    both_false = 0
    for b, c in zip(baseline, candidate, strict=True):
        if b and c:
            both_true += 1
        elif b and not c:
            baseline_only += 1
        elif not b and c:
            candidate_only += 1
        else:
            both_false += 1
    return McNemarResult(
        n=len(baseline),
        both_true=both_true,
        baseline_only=baseline_only,
        candidate_only=candidate_only,
        both_false=both_false,
        p_value=exact_mcnemar_pvalue(baseline_only, candidate_only),
    )


def compute_brier_score(probs: Sequence[float], outcomes: Sequence[bool]) -> float:
    """Compute Brier score strictly on max(probabilities) (#598)."""
    if not probs or len(probs) != len(outcomes):
        raise ValueError("probs and outcomes must be non-empty and equal length")
    for p in probs:
        _validate_unit_interval("max_prob", p)
    return sum((p - (1.0 if y else 0.0)) ** 2 for p, y in zip(probs, outcomes, strict=True)) / len(
        probs
    )


def compute_ece(
    probs: Sequence[float],
    outcomes: Sequence[bool],
    *,
    num_bins: int = 10,
) -> float:
    """Compute Expected Calibration Error strictly on max(probabilities) (#598)."""
    if not probs or len(probs) != len(outcomes):
        raise ValueError("probs and outcomes must be non-empty and equal length")
    if num_bins < 1:
        raise ValueError(f"num_bins must be >= 1, got {num_bins}")
    for p in probs:
        _validate_unit_interval("max_prob", p)
    n = len(probs)
    bin_probs: list[list[float]] = [[] for _ in range(num_bins)]
    bin_outcomes: list[list[float]] = [[] for _ in range(num_bins)]
    for p, y in zip(probs, outcomes, strict=True):
        idx = min(int(p * num_bins), num_bins - 1)
        bin_probs[idx].append(p)
        bin_outcomes[idx].append(1.0 if y else 0.0)
    ece = 0.0
    for bp, bo in zip(bin_probs, bin_outcomes, strict=True):
        if not bp:
            continue
        avg_conf = sum(bp) / len(bp)
        avg_acc = sum(bo) / len(bo)
        ece += (len(bp) / n) * abs(avg_acc - avg_conf)
    return ece


@dataclass(frozen=True, slots=True)
class PairedBootstrapCI:
    """Deterministic paired bootstrap 95% CI on Brier and ECE deltas (candidate - baseline)."""

    n: int
    n_resamples: int
    seed: int
    baseline_brier: float
    candidate_brier: float
    brier_delta: float
    brier_ci_low: float
    brier_ci_high: float
    baseline_ece: float
    candidate_ece: float
    ece_delta: float
    ece_ci_low: float
    ece_ci_high: float


def _percentile(sorted_vals: Sequence[float], q: float) -> float:
    if not sorted_vals:
        raise ValueError("Cannot compute percentile of empty sequence")
    pos = q * (len(sorted_vals) - 1)
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return sorted_vals[lo]
    weight = pos - lo
    return sorted_vals[lo] * (1.0 - weight) + sorted_vals[hi] * weight


def paired_bootstrap_calibration_ci(  # noqa: PLR0913
    baseline_probs: Sequence[float],
    baseline_outcomes: Sequence[bool],
    candidate_probs: Sequence[float],
    candidate_outcomes: Sequence[bool],
    *,
    n_resamples: int = 2000,
    seed: int = 42,
    num_bins: int = 10,
) -> PairedBootstrapCI:
    """Compute paired bootstrap 95% CIs for Brier and ECE deltas (candidate - baseline)."""
    n = len(baseline_probs)
    if n == 0 or not (
        len(baseline_outcomes) == len(candidate_probs) == len(candidate_outcomes) == n
    ):
        raise ValueError("All four input sequences must be non-empty and have equal length")
    if n_resamples < 1:
        raise ValueError(f"n_resamples must be >= 1, got {n_resamples}")

    base_brier = compute_brier_score(baseline_probs, baseline_outcomes)
    cand_brier = compute_brier_score(candidate_probs, candidate_outcomes)
    base_ece = compute_ece(baseline_probs, baseline_outcomes, num_bins=num_bins)
    cand_ece = compute_ece(candidate_probs, candidate_outcomes, num_bins=num_bins)

    rng = random.Random(seed)  # noqa: S311
    brier_deltas: list[float] = []
    ece_deltas: list[float] = []
    for _ in range(n_resamples):
        idxs = [rng.randrange(n) for _ in range(n)]
        bp = [baseline_probs[i] for i in idxs]
        bo = [baseline_outcomes[i] for i in idxs]
        cp = [candidate_probs[i] for i in idxs]
        co = [candidate_outcomes[i] for i in idxs]
        brier_deltas.append(compute_brier_score(cp, co) - compute_brier_score(bp, bo))
        ece_deltas.append(
            compute_ece(cp, co, num_bins=num_bins) - compute_ece(bp, bo, num_bins=num_bins)
        )

    brier_deltas.sort()
    ece_deltas.sort()
    return PairedBootstrapCI(
        n=n,
        n_resamples=n_resamples,
        seed=seed,
        baseline_brier=base_brier,
        candidate_brier=cand_brier,
        brier_delta=cand_brier - base_brier,
        brier_ci_low=_percentile(brier_deltas, 0.025),
        brier_ci_high=_percentile(brier_deltas, 0.975),
        baseline_ece=base_ece,
        candidate_ece=cand_ece,
        ece_delta=cand_ece - base_ece,
        ece_ci_low=_percentile(ece_deltas, 0.025),
        ece_ci_high=_percentile(ece_deltas, 0.975),
    )
