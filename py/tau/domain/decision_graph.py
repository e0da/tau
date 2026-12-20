"""Pure 3-valued Strong Kleene (K_3) decision graph composition engine (#601).

Implements the formal model in models/decision_graph/algebra.qnt:
  - 3-valued verdict domain: ``pass | fail | abstain`` (fail < abstain < pass)
  - #598-grounded leaf metadata keeping ``confidence`` (concentration, NOT P(correct))
    separate from ``max_prob`` (max(probabilities) for Brier/ECE)
  - All 7 combinators: all, any, k_of_n, sequence, branch, map, fallback
  - Worked examples: ``tau pr ready`` (5-condition all) and ``risk`` decomposition
  - Strangler-fig shadow differential-testing runner (``run_shadow``)
"""

from __future__ import annotations

import hashlib
import json
import math
import random
from collections.abc import Callable, Mapping, Sequence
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


def evaluate_risk_decomposition(  # noqa: PLR0913
    *,
    touches_accounting: Verdict,
    touches_auth: Verdict,
    touches_data_migration: Verdict,
    touches_public_api: Verdict,
    missing_tests: Verdict,
    human_verdict: Verdict | None = None,
    k: int = 1,
) -> RiskDecision:
    """Worked example 2: 5 atomic risk leaves -> k-of-5 (default k=1) -> fallback human_review.

    Each leaf encodes whether that risk factor is present:
      - ``pass``: risk factor is present (``yes``) -> triggers ``high`` risk
      - ``fail``: risk factor is absent (``no``)
      - ``abstain``: below per-question ``min_confidence``
    """
    verdicts = (
        touches_accounting,
        touches_auth,
        touches_data_migration,
        touches_public_api,
        missing_tests,
    )
    combined = eval_any(verdicts) if k == 1 else eval_k_of_n(k, verdicts)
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


@dataclass(frozen=True, slots=True)
class TraceNode:
    """Immutable node-level execution trace for decision-graph observability."""

    node_id: str
    kind: str
    verdict: Verdict
    short_circuited: bool = False
    confidence: float | None = None
    max_prob: float | None = None
    reason: str = ""
    children: tuple[TraceNode, ...] = ()

    def __post_init__(self) -> None:
        if self.verdict not in VERDICTS:
            raise ValueError(f"Invalid verdict: {self.verdict!r}")
        if self.confidence is not None:
            _validate_unit_interval("confidence", self.confidence)
        if self.max_prob is not None:
            _validate_unit_interval("max_prob", self.max_prob)


def trace_leaf(
    leaf: LeafResult,
    *,
    node_id: str | None = None,
    reason: str | None = None,
) -> TraceNode:
    """Convert an evaluated LeafResult into a leaf TraceNode."""
    return TraceNode(
        node_id=node_id or leaf.name,
        kind=leaf.kind,
        verdict=leaf.verdict,
        short_circuited=False,
        confidence=leaf.confidence,
        max_prob=leaf.max_prob,
        reason=leaf.evidence if reason is None else reason,
    )


def _coerce_leaf_trace(name: str, value: Verdict | LeafResult) -> TraceNode:
    if isinstance(value, LeafResult):
        return trace_leaf(value, node_id=name)
    return TraceNode(node_id=name, kind="leaf", verdict=value)


def trace_all(children: Sequence[TraceNode], *, node_id: str = "all") -> TraceNode:
    """Traced Strong Kleene K_3 conjunction."""
    child_tuple = tuple(children)
    verdict = eval_all([c.verdict for c in child_tuple])
    if verdict == FAIL:
        failed = ", ".join(c.node_id for c in child_tuple if c.verdict == FAIL)
        reason = f"failed: {failed}"
    elif verdict == ABSTAIN:
        abstained = ", ".join(c.node_id for c in child_tuple if c.verdict == ABSTAIN)
        reason = f"abstained: {abstained}"
    else:
        reason = "all passed"
    return TraceNode(
        node_id=node_id,
        kind="all",
        verdict=verdict,
        reason=reason,
        children=child_tuple,
    )


def trace_any(children: Sequence[TraceNode], *, node_id: str = "any") -> TraceNode:
    """Traced Strong Kleene K_3 disjunction."""
    child_tuple = tuple(children)
    verdict = eval_any([c.verdict for c in child_tuple])
    if verdict == PASS:
        triggered = ", ".join(c.node_id for c in child_tuple if c.verdict == PASS)
        reason = f"triggered: {triggered}"
    elif verdict == ABSTAIN:
        abstained = ", ".join(c.node_id for c in child_tuple if c.verdict == ABSTAIN)
        reason = f"abstained: {abstained}"
    else:
        reason = "none passed"
    return TraceNode(
        node_id=node_id,
        kind="any",
        verdict=verdict,
        reason=reason,
        children=child_tuple,
    )


def trace_k_of_n(k: int, children: Sequence[TraceNode], *, node_id: str = "k_of_n") -> TraceNode:
    """Traced Strong Kleene K_3 threshold combinator."""
    child_tuple = tuple(children)
    verdict = eval_k_of_n(k, [c.verdict for c in child_tuple])
    passes = sum(1 for c in child_tuple if c.verdict == PASS)
    return TraceNode(
        node_id=node_id,
        kind="k_of_n",
        verdict=verdict,
        reason=f"{passes}/{len(child_tuple)} passed (need {k})",
        children=child_tuple,
    )


def trace_sequence(steps: Sequence[SequenceStep], *, node_id: str = "sequence") -> TraceNode:
    """Traced short-circuiting sequence; skipped trailing steps have short_circuited=True."""
    acc: Verdict = PASS
    total_cost = 0.0
    saved_cost = 0.0
    children: list[TraceNode] = []
    short_circuited_at: str | None = None

    for idx, step in enumerate(steps):
        v = step.evaluator()
        if v not in VERDICTS:
            raise ValueError(f"Unknown verdict: {v!r}")
        total_cost += step.cost
        children.append(
            TraceNode(
                node_id=step.name,
                kind="step",
                verdict=v,
                short_circuited=False,
                reason=f"cost={step.cost:g}",
            )
        )
        if v == FAIL:
            acc = FAIL
            short_circuited_at = step.name
            for skipped in steps[idx + 1 :]:
                saved_cost += skipped.cost
                children.append(
                    TraceNode(
                        node_id=skipped.name,
                        kind="step",
                        verdict=ABSTAIN,
                        short_circuited=True,
                        reason=f"skipped (saved cost={skipped.cost:g})",
                    )
                )
            break
        if v == ABSTAIN:
            acc = ABSTAIN

    did_short_circuit = short_circuited_at is not None and any(c.short_circuited for c in children)
    if short_circuited_at is not None:
        reason = f"stopped at {short_circuited_at} (cost={total_cost:g}, saved={saved_cost:g})"
    else:
        reason = f"completed {len(steps)}/{len(steps)} (cost={total_cost:g})"

    return TraceNode(
        node_id=node_id,
        kind="sequence",
        verdict=acc,
        short_circuited=did_short_circuit,
        reason=reason,
        children=tuple(children),
    )


def trace_branch(
    *,
    declared_nodes: frozenset[str],
    target: str,
    evaluator: Callable[[str], TraceNode],
    node_id: str = "branch",
    depth: int = 1,
    max_depth: int = MAX_DEPTH,
) -> TraceNode:
    """Traced selective-functor branch enforcing static declared_nodes membership."""
    if depth > max_depth:
        raise ValueError(f"branch depth {depth} exceeds max_depth {max_depth}")
    if target not in declared_nodes:
        raise ValueError(
            f"branch target {target!r} is not in declared_nodes {sorted(declared_nodes)}"
        )
    child = evaluator(target)
    return TraceNode(
        node_id=node_id,
        kind="branch",
        verdict=child.verdict,
        reason=f"target={target}",
        children=(child,),
    )


def trace_map[T](
    items: Sequence[T],
    evaluator: Callable[[T], TraceNode],
    *,
    reducer: ReducerKind = "all",
    k: int = 1,
    node_id: str = "map",
) -> TraceNode:
    """Traced per-item map combinator with all, any, or k_of_n reduction."""
    children = tuple(evaluator(item) for item in items)
    verdicts: list[Verdict] = [c.verdict for c in children]
    if reducer == "all":
        verdict = eval_all(verdicts)
        reason = "reducer=all"
    elif reducer == "any":
        verdict = eval_any(verdicts)
        reason = "reducer=any"
    elif reducer == "k_of_n":
        verdict = eval_k_of_n(k, verdicts)
        reason = f"reducer=k_of_n(k={k})"
    else:
        raise ValueError(f"Unknown reducer: {reducer!r}")
    return TraceNode(
        node_id=node_id,
        kind="map",
        verdict=verdict,
        reason=reason,
        children=children,
    )


def trace_fallback(
    resolvers: Sequence[tuple[str, Callable[[], TraceNode]]],
    *,
    node_id: str = "fallback",
    max_depth: int = MAX_DEPTH,
) -> TraceNode:
    """Traced fallback escalation; records unexecuted trailing resolvers as short_circuited."""
    if not resolvers:
        raise ValueError("fallback requires at least one resolver")
    if len(resolvers) > max_depth:
        raise ValueError(f"fallback chain length {len(resolvers)} exceeds max_depth {max_depth}")
    children: list[TraceNode] = []
    for idx, (name, fn) in enumerate(resolvers):
        child = fn()
        children.append(child)
        if child.verdict != ABSTAIN:
            skipped = resolvers[idx + 1 :]
            for skipped_name, _ in skipped:
                children.append(
                    TraceNode(
                        node_id=skipped_name,
                        kind="resolver",
                        verdict=ABSTAIN,
                        short_circuited=True,
                        reason="skipped (resolved earlier)",
                    )
                )
            return TraceNode(
                node_id=node_id,
                kind="fallback",
                verdict=child.verdict,
                short_circuited=bool(skipped),
                reason=f"resolved_by={name}",
                children=tuple(children),
            )
    raise ValueError("fallback chain exhausted without a non-abstaining terminal (human) decision")


def render_trace(node: TraceNode, *, indent: int = 0) -> str:
    """Render a TraceNode tree into a deterministic, human-readable ASCII trace."""
    prefix = "  " * indent
    meta: list[str] = []
    if node.short_circuited and not node.children:
        meta.append("SHORT-CIRCUITED")
    if node.confidence is not None:
        meta.append(f"conf={node.confidence:.2f}")
    if node.max_prob is not None:
        meta.append(f"p={node.max_prob:.2f}")
    if node.reason:
        meta.append(node.reason)
    suffix = f" ({', '.join(meta)})" if meta else ""
    lines = [f"{prefix}[{node.kind}] {node.node_id} -> {node.verdict}{suffix}"]
    for child in node.children:
        lines.append(render_trace(child, indent=indent + 1))
    return "\n".join(lines)


def evaluate_pr_ready_traced(
    *,
    ci_green: Verdict | LeafResult,
    approved: Verdict | LeafResult,
    no_unresolved_threads: Verdict | LeafResult,
    carried_approval_patch_id: Verdict | LeafResult,
    not_draft: Verdict | LeafResult,
    node_id: str = "pr_ready",
) -> TraceNode:
    """Traced worked example 1: 5-condition ``tau pr ready`` all sign-off graph."""
    children = (
        _coerce_leaf_trace("ci_green", ci_green),
        _coerce_leaf_trace("approved", approved),
        _coerce_leaf_trace("no_unresolved_threads", no_unresolved_threads),
        _coerce_leaf_trace("carried_approval_patch_id", carried_approval_patch_id),
        _coerce_leaf_trace("not_draft", not_draft),
    )
    return trace_all(children, node_id=node_id)


def evaluate_risk_decomposition_traced(  # noqa: PLR0913
    *,
    touches_accounting: Verdict | LeafResult,
    touches_auth: Verdict | LeafResult,
    touches_data_migration: Verdict | LeafResult,
    touches_public_api: Verdict | LeafResult,
    missing_tests: Verdict | LeafResult,
    human_verdict: Verdict | None = None,
    k: int = 1,
    node_id: str = "risk_decomposition",
) -> tuple[RiskDecision, TraceNode]:
    """Traced worked example 2: 5 atomic risk leaves -> k-of-5 (default k=1) -> human_review."""
    leaf_nodes = (
        _coerce_leaf_trace("touches_accounting", touches_accounting),
        _coerce_leaf_trace("touches_auth", touches_auth),
        _coerce_leaf_trace("touches_data_migration", touches_data_migration),
        _coerce_leaf_trace("touches_public_api", touches_public_api),
        _coerce_leaf_trace("missing_tests", missing_tests),
    )
    combined_node = (
        trace_any(leaf_nodes, node_id="risk_factors")
        if k == 1
        else trace_k_of_n(k, leaf_nodes, node_id="risk_factors")
    )
    decision = evaluate_risk_decomposition(
        touches_accounting=leaf_nodes[0].verdict,
        touches_auth=leaf_nodes[1].verdict,
        touches_data_migration=leaf_nodes[2].verdict,
        touches_public_api=leaf_nodes[3].verdict,
        missing_tests=leaf_nodes[4].verdict,
        human_verdict=human_verdict,
        k=k,
    )
    children: list[TraceNode] = [combined_node]
    if combined_node.verdict == ABSTAIN:
        if human_verdict is None:
            children.append(
                TraceNode(
                    node_id="human_review",
                    kind="human",
                    verdict=ABSTAIN,
                    reason="pending human decision",
                )
            )
        else:
            children.append(
                TraceNode(
                    node_id="human_review",
                    kind="human",
                    verdict=human_verdict,
                    reason=f"resolved as {decision.risk_label}",
                )
            )
    else:
        children.append(
            TraceNode(
                node_id="human_review",
                kind="human",
                verdict=ABSTAIN,
                short_circuited=True,
                reason="skipped (resolved by combiner)",
            )
        )
    root = TraceNode(
        node_id=node_id,
        kind="risk_graph",
        verdict=decision.final_verdict,
        short_circuited=combined_node.verdict != ABSTAIN,
        reason=f"risk={decision.risk_label}, resolved_by={decision.resolved_by}",
        children=tuple(children),
    )
    return decision, root


@dataclass(frozen=True, slots=True)
class FileRiskLeaves:
    """Per-file 5-leaf risk inputs for PR-level map evaluation."""

    path: str
    touches_accounting: Verdict | LeafResult
    touches_auth: Verdict | LeafResult
    touches_data_migration: Verdict | LeafResult
    touches_public_api: Verdict | LeafResult
    missing_tests: Verdict | LeafResult
    human_verdict: Verdict | None = None


def evaluate_pr_risk_map(
    files: Sequence[FileRiskLeaves],
    *,
    reducer: ReducerKind = "any",
    k: int = 1,
    node_id: str = "pr_risk_map",
) -> TraceNode:
    """Map the 5-leaf risk decomposition over multiple PR files with a full per-file trace."""

    def _eval_file(item: FileRiskLeaves) -> TraceNode:
        _, trace = evaluate_risk_decomposition_traced(
            touches_accounting=item.touches_accounting,
            touches_auth=item.touches_auth,
            touches_data_migration=item.touches_data_migration,
            touches_public_api=item.touches_public_api,
            missing_tests=item.missing_tests,
            human_verdict=item.human_verdict,
            node_id=item.path,
        )
        return trace

    return trace_map(files, _eval_file, reducer=reducer, k=k, node_id=node_id)


TRIAGE_TARGETS: frozenset[str] = frozenset({"fast_path", "deep_review"})


def evaluate_triage_branch(
    *,
    precheck_fast_path: bool,
    fast_path_fn: Callable[[], TraceNode],
    deep_review_fn: Callable[[], TraceNode],
    human_verdict: Verdict,
    node_id: str = "triage_graph",
) -> TraceNode:
    """Non-flat triage graph: deterministic pre-check -> static branch -> fallback human_review."""
    if human_verdict not in (PASS, FAIL):
        raise ValueError("human_review terminal must resolve to 'pass' or 'fail'")
    target = "fast_path" if precheck_fast_path else "deep_review"
    precheck_node = TraceNode(
        node_id="deterministic_precheck",
        kind="deterministic",
        verdict=PASS if precheck_fast_path else FAIL,
        reason=f"routed to {target}",
    )

    def _run_target(selected: str) -> TraceNode:
        return fast_path_fn() if selected == "fast_path" else deep_review_fn()

    fallback_node = trace_fallback(
        [
            (
                "branch_triage",
                lambda: trace_branch(
                    declared_nodes=TRIAGE_TARGETS,
                    target=target,
                    evaluator=_run_target,
                    node_id="branch_triage",
                ),
            ),
            (
                "human_review",
                lambda: TraceNode(
                    node_id="human_review",
                    kind="human",
                    verdict=human_verdict,
                    reason="escalated on abstain",
                ),
            ),
        ],
        node_id="triage_fallback",
    )
    return TraceNode(
        node_id=node_id,
        kind="triage",
        verdict=fallback_node.verdict,
        reason=f"target={target}, {fallback_node.reason}",
        children=(precheck_node, fallback_node),
    )


@dataclass(frozen=True, slots=True)
class TracedShadowResult:
    """Shadow differential-testing result paired with the graph's execution trace."""

    shadow: ShadowResult
    graph_trace: TraceNode


def run_shadow_traced(
    *,
    case_id: str,
    legacy_fn: Callable[[], Verdict],
    graph_trace_fn: Callable[[], TraceNode],
    verify_reproducible: bool = True,
) -> TracedShadowResult:
    """Run traced decision graph in shadow while legacy_fn remains authoritative."""
    first_trace = graph_trace_fn()
    first_used = False

    def _graph_verdict() -> Verdict:
        nonlocal first_used
        if not first_used:
            first_used = True
            return first_trace.verdict
        return graph_trace_fn().verdict

    shadow = run_shadow(
        case_id=case_id,
        legacy_fn=legacy_fn,
        graph_fn=_graph_verdict,
        verify_reproducible=verify_reproducible,
    )
    return TracedShadowResult(shadow=shadow, graph_trace=first_trace)


DagNodeKind = Literal["leaf", "all", "any", "k_of_n", "sequence", "fallback"]
DAG_NODE_KINDS: frozenset[DagNodeKind] = frozenset(
    {"leaf", "all", "any", "k_of_n", "sequence", "fallback"}
)


@dataclass(frozen=True, slots=True)
class DagNodeSpec:
    """Declarative node specification in a general decision DAG."""

    node_id: str
    kind: DagNodeKind
    children: tuple[str, ...] = ()
    evaluator: Callable[[], Verdict | LeafResult] | None = None
    k: int = 1
    cost: int = 1

    def __post_init__(self) -> None:
        if self.kind not in DAG_NODE_KINDS:
            raise ValueError(f"Invalid DAG node kind: {self.kind!r}")
        if self.cost < 0:
            raise ValueError(f"DAG node cost must be >= 0, got {self.cost}")
        if self.kind == "leaf" and self.evaluator is None:
            raise ValueError(f"Leaf node {self.node_id!r} requires an evaluator")
        if self.kind != "leaf" and not self.children:
            raise ValueError(f"Combinator node {self.node_id!r} ({self.kind}) requires children")


@dataclass(frozen=True, slots=True)
class DagExecutionResult:
    """Result of memoized, budget-safe DAG execution matching decision_graph_execution.qnt."""

    root_id: str
    verdict: Verdict
    resolved_by: Literal["graph", "human"]
    budget_exhausted: bool
    steps_consumed: int
    eval_counts: dict[str, int]
    trace: TraceNode


def _validate_dag_references(nodes: Mapping[str, DagNodeSpec], root_id: str) -> None:
    if root_id not in nodes:
        raise ValueError(f"DAG root_id {root_id!r} not found in nodes")
    for node_id, spec in nodes.items():
        if spec.node_id != node_id:
            raise ValueError(f"DAG key {node_id!r} does not match spec.node_id {spec.node_id!r}")
        for child_id in spec.children:
            if child_id not in nodes:
                raise ValueError(f"DAG node {node_id!r} references unknown child {child_id!r}")


def _validate_dag_acyclic(nodes: Mapping[str, DagNodeSpec], root_id: str) -> None:
    _validate_dag_references(nodes, root_id)
    color: dict[str, int] = {}

    def _dfs(nid: str) -> None:
        color[nid] = 1
        for child_id in nodes[nid].children:
            state = color.get(child_id, 0)
            if state == 1:
                raise ValueError(f"Cycle detected in decision DAG involving {child_id!r}")
            if state == 0:
                _dfs(child_id)
        color[nid] = 2

    for nid in nodes:
        if color.get(nid, 0) == 0:
            _dfs(nid)


class _DagExecutor:
    def __init__(
        self,
        nodes: Mapping[str, DagNodeSpec],
        *,
        max_steps: int | None,
    ) -> None:
        self._nodes = nodes
        self._max_steps = max_steps
        self.memo: dict[str, TraceNode] = {}
        self.eval_counts: dict[str, int] = {}
        self.steps_consumed = 0
        self.budget_exhausted = False

    def _consume_budget(self, spec: DagNodeSpec) -> bool:
        if self._max_steps is not None and self.steps_consumed + spec.cost > self._max_steps:
            self.budget_exhausted = True
            return False
        self.steps_consumed += spec.cost
        self.eval_counts[spec.node_id] = self.eval_counts.get(spec.node_id, 0) + 1
        return True

    def _exhausted_node(self, spec: DagNodeSpec) -> TraceNode:
        return TraceNode(
            node_id=spec.node_id,
            kind=spec.kind,
            verdict=ABSTAIN,
            short_circuited=True,
            reason=(
                f"budget exhausted (consumed={self.steps_consumed}, max_steps={self._max_steps})"
            ),
        )

    def evaluate(self, node_id: str) -> TraceNode:
        if node_id in self.memo:
            return self.memo[node_id]
        spec = self._nodes[node_id]
        if not self._consume_budget(spec):
            return self._exhausted_node(spec)
        if spec.kind == "leaf":
            if spec.evaluator is None:
                raise ValueError(f"Leaf node {spec.node_id!r} requires an evaluator")
            node = _coerce_leaf_trace(spec.node_id, spec.evaluator())
            self.memo[node_id] = node
            return node
        if spec.kind == "sequence":
            node = self._eval_sequence(spec)
        elif spec.kind == "fallback":
            node = self._eval_fallback(spec)
        else:
            node = self._eval_eager(spec)
        if not self.budget_exhausted:
            self.memo[node_id] = node
        return node

    def _eval_eager(self, spec: DagNodeSpec) -> TraceNode:
        children: list[TraceNode] = []
        for child_id in spec.children:
            child = self.evaluate(child_id)
            children.append(child)
            if self.budget_exhausted:
                return TraceNode(
                    node_id=spec.node_id,
                    kind=spec.kind,
                    verdict=ABSTAIN,
                    short_circuited=True,
                    reason="budget exhausted during child evaluation",
                    children=tuple(children),
                )
        if spec.kind == "all":
            return trace_all(children, node_id=spec.node_id)
        if spec.kind == "any":
            return trace_any(children, node_id=spec.node_id)
        return trace_k_of_n(spec.k, children, node_id=spec.node_id)

    def _eval_sequence(self, spec: DagNodeSpec) -> TraceNode:
        acc: Verdict = PASS
        children: list[TraceNode] = []
        short_circuited = False
        for idx, child_id in enumerate(spec.children):
            child = self.evaluate(child_id)
            children.append(child)
            if self.budget_exhausted:
                return TraceNode(
                    node_id=spec.node_id,
                    kind="sequence",
                    verdict=ABSTAIN,
                    short_circuited=True,
                    reason="budget exhausted during sequence",
                    children=tuple(children),
                )
            if child.verdict == FAIL:
                acc = FAIL
                for skipped_id in spec.children[idx + 1 :]:
                    short_circuited = True
                    children.append(
                        TraceNode(
                            node_id=skipped_id,
                            kind=self._nodes[skipped_id].kind,
                            verdict=ABSTAIN,
                            short_circuited=True,
                            reason="skipped (sequence short-circuit)",
                        )
                    )
                break
            if child.verdict == ABSTAIN:
                acc = ABSTAIN
        return TraceNode(
            node_id=spec.node_id,
            kind="sequence",
            verdict=acc,
            short_circuited=short_circuited,
            reason=f"sequence={acc}",
            children=tuple(children),
        )

    def _eval_fallback(self, spec: DagNodeSpec) -> TraceNode:
        children: list[TraceNode] = []
        for idx, child_id in enumerate(spec.children):
            child = self.evaluate(child_id)
            children.append(child)
            if self.budget_exhausted:
                return TraceNode(
                    node_id=spec.node_id,
                    kind="fallback",
                    verdict=ABSTAIN,
                    short_circuited=True,
                    reason="budget exhausted during fallback",
                    children=tuple(children),
                )
            if child.verdict != ABSTAIN:
                skipped = spec.children[idx + 1 :]
                for skipped_id in skipped:
                    children.append(
                        TraceNode(
                            node_id=skipped_id,
                            kind=self._nodes[skipped_id].kind,
                            verdict=ABSTAIN,
                            short_circuited=True,
                            reason="skipped (resolved earlier)",
                        )
                    )
                return TraceNode(
                    node_id=spec.node_id,
                    kind="fallback",
                    verdict=child.verdict,
                    short_circuited=bool(skipped),
                    reason=f"resolved_by={child_id}",
                    children=tuple(children),
                )
        return TraceNode(
            node_id=spec.node_id,
            kind="fallback",
            verdict=ABSTAIN,
            reason="all fallback children abstained",
            children=tuple(children),
        )


def evaluate_dag_traced(
    nodes: Mapping[str, DagNodeSpec],
    *,
    root_id: str,
    max_steps: int | None = None,
    human_verdict: Verdict | None = None,
) -> DagExecutionResult:
    """Execute a general decision DAG with static cycle refusal, memoization, and budget safety."""
    if max_steps is not None and max_steps < 0:
        raise ValueError(f"max_steps must be >= 0, got {max_steps}")
    _validate_dag_acyclic(nodes, root_id)

    executor = _DagExecutor(nodes, max_steps=max_steps)
    root_trace = executor.evaluate(root_id)

    if executor.budget_exhausted:
        if human_verdict is None:
            human_node = TraceNode(
                node_id="human_review",
                kind="human",
                verdict=ABSTAIN,
                reason="budget exhausted; pending human decision",
            )
            final_verdict: Verdict = ABSTAIN
        else:
            if human_verdict not in (PASS, FAIL):
                raise ValueError("human_review terminal must resolve to 'pass' or 'fail'")
            human_node = TraceNode(
                node_id="human_review",
                kind="human",
                verdict=human_verdict,
                reason="budget exhausted; resolved by human",
            )
            final_verdict = human_verdict
        wrapped = TraceNode(
            node_id=root_id,
            kind="dag_budget_fallback",
            verdict=final_verdict,
            short_circuited=True,
            reason=f"budget exhausted ({executor.steps_consumed}/{max_steps}) -> human",
            children=(root_trace, human_node),
        )
        return DagExecutionResult(
            root_id=root_id,
            verdict=final_verdict,
            resolved_by="human",
            budget_exhausted=True,
            steps_consumed=executor.steps_consumed,
            eval_counts=dict(executor.eval_counts),
            trace=wrapped,
        )

    return DagExecutionResult(
        root_id=root_id,
        verdict=root_trace.verdict,
        resolved_by="graph",
        budget_exhausted=False,
        steps_consumed=executor.steps_consumed,
        eval_counts=dict(executor.eval_counts),
        trace=root_trace,
    )


def _validate_human_verdict(human_verdict: Verdict) -> None:
    if human_verdict not in (PASS, FAIL):
        raise ValueError(f"human_verdict must be 'pass' or 'fail', got {human_verdict!r}")


def _coerce_named_verdicts(
    items: Mapping[str, Verdict] | Sequence[tuple[str, Verdict]],
) -> tuple[tuple[str, Verdict], ...]:
    pairs = tuple(items.items()) if isinstance(items, Mapping) else tuple(items)
    for name, verdict in pairs:
        if verdict not in VERDICTS:
            raise ValueError(f"Unknown verdict for {name!r}: {verdict!r}")
    return pairs


def evaluate_asymmetric_deferral(
    score: float,
    tau_low: float,
    tau_high: float,
    next_tier_fn: Callable[[], TraceNode | Verdict],
    human_verdict: Verdict,
    *,
    node_id: str = "asymmetric_deferral",
) -> TraceNode:
    """Quint-0018 topology 1: dual-threshold asymmetric deferral with escalation."""
    _validate_unit_interval("score", score)
    _validate_unit_interval("tau_low", tau_low)
    _validate_unit_interval("tau_high", tau_high)
    if tau_low > tau_high:
        raise ValueError(f"Expected tau_low <= tau_high, got {tau_low} > {tau_high}")
    _validate_human_verdict(human_verdict)

    if score < tau_low:
        gate_node = TraceNode(
            node_id="threshold_gate",
            kind="heuristic",
            verdict=PASS,
            reason=f"score={score:.4f} < tau_low={tau_low:.4f}",
        )
        skipped_tier = TraceNode(
            node_id="next_tier",
            kind="resolver",
            verdict=ABSTAIN,
            short_circuited=True,
            reason="skipped (below tau_low)",
        )
        return TraceNode(
            node_id=node_id,
            kind="asymmetric_deferral",
            verdict=PASS,
            short_circuited=True,
            reason="resolved_by=threshold_gate",
            children=(gate_node, skipped_tier),
        )

    if score > tau_high:
        gate_node = TraceNode(
            node_id="threshold_gate",
            kind="heuristic",
            verdict=FAIL,
            reason=f"score={score:.4f} > tau_high={tau_high:.4f}",
        )
        skipped_tier = TraceNode(
            node_id="next_tier",
            kind="resolver",
            verdict=ABSTAIN,
            short_circuited=True,
            reason="skipped (above tau_high)",
        )
        return TraceNode(
            node_id=node_id,
            kind="asymmetric_deferral",
            verdict=FAIL,
            short_circuited=True,
            reason="resolved_by=threshold_gate",
            children=(gate_node, skipped_tier),
        )

    gate_node = TraceNode(
        node_id="threshold_gate",
        kind="heuristic",
        verdict=ABSTAIN,
        reason=f"tau_low={tau_low:.4f} <= score={score:.4f} <= tau_high={tau_high:.4f}",
    )

    def _eval_next_tier() -> TraceNode:
        res = next_tier_fn()
        if isinstance(res, TraceNode):
            return res
        return TraceNode(node_id="next_tier", kind="system_one", verdict=res)

    fallback_node = trace_fallback(
        [
            ("next_tier", _eval_next_tier),
            (
                "human_review",
                lambda: TraceNode(
                    node_id="human_review",
                    kind="human",
                    verdict=human_verdict,
                    reason="escalated on abstain",
                ),
            ),
        ],
        node_id="deferral_fallback",
    )
    return TraceNode(
        node_id=node_id,
        kind="asymmetric_deferral",
        verdict=fallback_node.verdict,
        short_circuited=fallback_node.short_circuited,
        reason=fallback_node.reason,
        children=(gate_node, fallback_node),
    )


def evaluate_router_specialist(
    router_fn: Callable[[], tuple[Verdict, Sequence[str]]],
    specialist_subgraphs: Mapping[str, Callable[[], TraceNode]],
    union_fallback_fn: Callable[[], TraceNode],
    *,
    reducer: ReducerKind = "all",
    node_id: str = "router_specialist",
) -> TraceNode:
    """Quint-0018 topology 2: router-to-specialist DAG with conservative union fallback."""
    if not specialist_subgraphs:
        raise ValueError("specialist_subgraphs must be non-empty")

    router_verdict, raw_targets = router_fn()
    if router_verdict not in VERDICTS:
        raise ValueError(f"Unknown router verdict: {router_verdict!r}")
    targets = tuple(raw_targets)

    if router_verdict == ABSTAIN:
        router_node = TraceNode(
            node_id="router",
            kind="system_one",
            verdict=ABSTAIN,
            reason="router abstained; running conservative union fallback",
        )
        union_node = union_fallback_fn()
        return TraceNode(
            node_id=node_id,
            kind="router_specialist",
            verdict=union_node.verdict,
            reason="resolved_by=union_fallback",
            children=(router_node, union_node),
        )

    if not targets:
        raise ValueError("router returned non-abstain verdict with empty targets")
    unknown = [t for t in targets if t not in specialist_subgraphs]
    if unknown:
        raise ValueError(
            f"router targets {unknown!r} not in specialist_subgraphs {sorted(specialist_subgraphs)}"
        )

    router_node = TraceNode(
        node_id="router",
        kind="system_one",
        verdict=router_verdict,
        reason=f"targets={','.join(targets)}",
    )
    declared = frozenset(specialist_subgraphs.keys())
    specialist_nodes = tuple(
        trace_branch(
            declared_nodes=declared,
            target=t,
            evaluator=lambda selected: specialist_subgraphs[selected](),
            node_id=f"specialist:{t}",
        )
        for t in targets
    )
    combined = (
        trace_all(specialist_nodes, node_id="specialists")
        if reducer == "all"
        else trace_any(specialist_nodes, node_id="specialists")
        if reducer == "any"
        else trace_k_of_n(1, specialist_nodes, node_id="specialists")
    )
    skipped_union = TraceNode(
        node_id="union_fallback",
        kind="resolver",
        verdict=ABSTAIN,
        short_circuited=True,
        reason="skipped (routed to specialists)",
    )
    return TraceNode(
        node_id=node_id,
        kind="router_specialist",
        verdict=combined.verdict,
        short_circuited=True,
        reason=f"resolved_by=specialists({','.join(targets)})",
        children=(router_node, combined, skipped_union),
    )


def evaluate_confirm_before_escalate(
    cheap_leaves: Mapping[str, Verdict] | Sequence[tuple[str, Verdict]],
    verifier_fn: Callable[[str], TraceNode | Verdict],
    human_verdict: Verdict,
    *,
    node_id: str = "confirm_before_escalate",
) -> TraceNode:
    """Quint-0018 topology 3: verify only triggered (fail/abstain) leaves; escalate abstain."""
    _validate_human_verdict(human_verdict)
    pairs = _coerce_named_verdicts(cheap_leaves)

    leaf_traces: list[TraceNode] = []
    for leaf_id, cheap_verdict in pairs:
        cheap_node = TraceNode(
            node_id=f"{leaf_id}:cheap",
            kind="system_one",
            verdict=cheap_verdict,
            reason="clear" if cheap_verdict == PASS else "triggered",
        )
        if cheap_verdict == PASS:
            skipped_verifier = TraceNode(
                node_id=f"{leaf_id}:verifier",
                kind="resolver",
                verdict=ABSTAIN,
                short_circuited=True,
                reason="skipped (cheap leaf clear)",
            )
            leaf_traces.append(
                TraceNode(
                    node_id=leaf_id,
                    kind="confirm_leaf",
                    verdict=PASS,
                    short_circuited=True,
                    reason="clear_by_cheap_leaf",
                    children=(cheap_node, skipped_verifier),
                )
            )
            continue

        def _run_verifier(target_id: str = leaf_id) -> TraceNode:
            res = verifier_fn(target_id)
            if isinstance(res, TraceNode):
                return res
            return TraceNode(node_id=f"{target_id}:verifier", kind="system_one", verdict=res)

        fb = trace_fallback(
            [
                (f"{leaf_id}:verifier", _run_verifier),
                (
                    f"{leaf_id}:human_review",
                    lambda target_id=leaf_id: TraceNode(
                        node_id=f"{target_id}:human_review",
                        kind="human",
                        verdict=human_verdict,
                        reason="escalated on verifier abstain",
                    ),
                ),
            ],
            node_id=f"{leaf_id}:confirm_fallback",
        )
        leaf_traces.append(
            TraceNode(
                node_id=leaf_id,
                kind="confirm_leaf",
                verdict=fb.verdict,
                short_circuited=fb.short_circuited,
                reason=fb.reason,
                children=(cheap_node, fb),
            )
        )

    combined = trace_all(leaf_traces, node_id="confirmed_leaves")
    return TraceNode(
        node_id=node_id,
        kind="confirm_before_escalate",
        verdict=combined.verdict,
        reason=combined.reason,
        children=(combined,),
    )


def evaluate_pr_topk_aggregator(
    file_verdicts: Mapping[str, Verdict] | Sequence[tuple[str, Verdict]],
    budget_k: int,
    human_verdict: Verdict,
    *,
    node_id: str = "pr_topk_aggregator",
) -> TraceNode:
    """Quint-0018 topology 4: top-k PR aggregator; never drops FAIL, escalates overflow."""
    if budget_k < 0:
        raise ValueError(f"budget_k must be >= 0, got {budget_k}")
    _validate_human_verdict(human_verdict)
    pairs = _coerce_named_verdicts(file_verdicts)

    inspected = pairs[:budget_k]
    overflow = pairs[budget_k:]

    children: list[TraceNode] = [
        TraceNode(node_id=path, kind="leaf", verdict=verdict, reason="inspected")
        for path, verdict in inspected
    ]
    for path, _ in overflow:
        children.append(
            TraceNode(
                node_id=path,
                kind="leaf",
                verdict=ABSTAIN,
                short_circuited=True,
                reason=f"uninspected overflow above budget_k={budget_k}",
            )
        )

    combined = trace_all(children, node_id="topk_files")
    if combined.verdict != ABSTAIN:
        skipped_human = TraceNode(
            node_id="human_review",
            kind="human",
            verdict=ABSTAIN,
            short_circuited=True,
            reason="skipped (resolved within budget_k)",
        )
        return TraceNode(
            node_id=node_id,
            kind="pr_topk_aggregator",
            verdict=combined.verdict,
            short_circuited=True,
            reason=f"resolved_by=topk_files (inspected={len(inspected)}, overflow={len(overflow)})",
            children=(combined, skipped_human),
        )

    human_node = TraceNode(
        node_id="human_review",
        kind="human",
        verdict=human_verdict,
        reason=(
            f"escalated (overflow={len(overflow)} above budget_k={budget_k})"
            if overflow
            else "escalated on abstain within budget_k"
        ),
    )
    return TraceNode(
        node_id=node_id,
        kind="pr_topk_aggregator",
        verdict=human_verdict,
        reason=f"resolved_by=human_review (inspected={len(inspected)}, overflow={len(overflow)})",
        children=(combined, human_node),
    )


@dataclass(frozen=True, slots=True)
class CostWeights:
    """Asymmetric misclassification and escalation costs for deferral calibration."""

    c_fn: float = 10.0
    c_fp: float = 1.0
    c_esc: float = 2.0

    def __post_init__(self) -> None:
        if not math.isfinite(self.c_fn) or self.c_fn < 0.0:
            raise ValueError(f"c_fn must be finite and >= 0, got {self.c_fn}")
        if not math.isfinite(self.c_fp) or self.c_fp < 0.0:
            raise ValueError(f"c_fp must be finite and >= 0, got {self.c_fp}")
        if not math.isfinite(self.c_esc) or self.c_esc < 0.0:
            raise ValueError(f"c_esc must be finite and >= 0, got {self.c_esc}")


@dataclass(frozen=True, slots=True)
class ScoredOutcome:
    """Grouped scored observation for out-of-fold threshold calibration."""

    group_id: str
    score: float
    actual_high: bool

    def __post_init__(self) -> None:
        _validate_unit_interval("score", self.score)


@dataclass(frozen=True, slots=True)
class ThresholdDecisionSummary:
    """Summary of asymmetric deferral threshold evaluation."""

    tau_low: float
    tau_high: float
    n: int
    fn: int
    fp: int
    esc: int
    tp: int
    tn: int
    total_regret: float
    mean_regret: float
    coverage: float
    selective_precision: float | None
    selective_recall: float | None


def _validate_target_base_rate(target_base_rate: float | None) -> None:
    if target_base_rate is not None and not (
        math.isfinite(target_base_rate) and 0.0 < target_base_rate < 1.0
    ):
        raise ValueError(f"target_base_rate must be finite and in (0, 1), got {target_base_rate}")


def _count_threshold_outcomes(
    outcomes: Sequence[ScoredOutcome],
    tau_low: float,
    tau_high: float,
) -> tuple[int, int, int, int, int, int]:
    fn = 0
    fp = 0
    esc_pos = 0
    esc_neg = 0
    tp = 0
    tn = 0
    for outcome in outcomes:
        if outcome.score < tau_low:
            if outcome.actual_high:
                fn += 1
            else:
                tn += 1
        elif outcome.score >= tau_high:
            if outcome.actual_high:
                tp += 1
            else:
                fp += 1
        elif outcome.actual_high:
            esc_pos += 1
        else:
            esc_neg += 1
    return fn, fp, esc_pos, esc_neg, tp, tn


def _summarize_threshold_counts(  # noqa: PLR0913
    *,
    tau_low: float,
    tau_high: float,
    fn: int,
    fp: int,
    esc_pos: int,
    esc_neg: int,
    tp: int,
    tn: int,
    costs: CostWeights,
    target_base_rate: float | None = None,
) -> ThresholdDecisionSummary:
    esc = esc_pos + esc_neg
    n = fn + fp + esc + tp + tn
    n_pos = fn + tp + esc_pos
    n_neg = fp + tn + esc_neg
    if target_base_rate is not None and n_pos > 0 and n_neg > 0:
        w_pos = (target_base_rate * n) / n_pos
        w_neg = ((1.0 - target_base_rate) * n) / n_neg
    else:
        w_pos = 1.0
        w_neg = 1.0
    total_regret = (
        costs.c_fn * (fn * w_pos)
        + costs.c_fp * (fp * w_neg)
        + costs.c_esc * (esc_pos * w_pos + esc_neg * w_neg)
    )
    mean_regret = total_regret / n if n > 0 else 0.0
    coverage = (n - esc) / n if n > 0 else 0.0
    selective_precision = tp / (tp + fp) if (tp + fp) > 0 else None
    selective_recall = tp / (tp + fn) if (tp + fn) > 0 else None
    return ThresholdDecisionSummary(
        tau_low=tau_low,
        tau_high=tau_high,
        n=n,
        fn=fn,
        fp=fp,
        esc=esc,
        tp=tp,
        tn=tn,
        total_regret=total_regret,
        mean_regret=mean_regret,
        coverage=coverage,
        selective_precision=selective_precision,
        selective_recall=selective_recall,
    )


def evaluate_thresholds(
    outcomes: Sequence[ScoredOutcome],
    tau_low: float,
    tau_high: float,
    costs: CostWeights = CostWeights(),
    *,
    target_base_rate: float | None = None,
) -> ThresholdDecisionSummary:
    """Evaluate asymmetric deferral thresholds ``(tau_low, tau_high)`` on scored outcomes.

    Scores in ``[0, 1]`` map to ``low`` when ``score < tau_low``, ``high`` when
    ``score >= tau_high``, and ``escalate`` otherwise. Because ``tau_high <= 1.0``,
    ``score == 1.0`` always maps to ``high``.
    """
    if not (0.0 <= tau_low <= tau_high <= 1.0):
        raise ValueError(
            f"thresholds must satisfy 0.0 <= tau_low <= tau_high <= 1.0, "
            f"got tau_low={tau_low}, tau_high={tau_high}"
        )
    _validate_target_base_rate(target_base_rate)
    fn, fp, esc_pos, esc_neg, tp, tn = _count_threshold_outcomes(outcomes, tau_low, tau_high)
    return _summarize_threshold_counts(
        tau_low=tau_low,
        tau_high=tau_high,
        fn=fn,
        fp=fp,
        esc_pos=esc_pos,
        esc_neg=esc_neg,
        tp=tp,
        tn=tn,
        costs=costs,
        target_base_rate=target_base_rate,
    )


def fit_conditional_cost_thresholds(
    outcomes: Sequence[ScoredOutcome],
    costs: CostWeights = CostWeights(),
    *,
    target_base_rate: float | None = None,
) -> tuple[float, float]:
    """Fit ``(tau_low, tau_high)`` minimizing regret via deterministic grid search.

    Searches cutpoints in ``[0, 1]`` under ``score < tau_low`` (``low``) and
    ``score >= tau_high`` (``high``), so ``score == 1.0`` always maps to ``high``.
    """
    _validate_target_base_rate(target_base_rate)
    if not outcomes:
        return (0.0, 1.0)
    cutpoints = sorted({0.0, 1.0, *(o.score for o in outcomes)})
    best_pair = (0.0, 1.0)
    best_key: tuple[float, float, float, float] | None = None
    for idx, tau_low in enumerate(cutpoints):
        for tau_high in cutpoints[idx:]:
            summary = evaluate_thresholds(
                outcomes,
                tau_low,
                tau_high,
                costs,
                target_base_rate=target_base_rate,
            )
            key = (summary.total_regret, -summary.coverage, tau_high - tau_low, tau_low)
            if best_key is None or key < best_key:
                best_key = key
                best_pair = (tau_low, tau_high)
    return best_pair


def leave_one_group_out_calibration(
    outcomes: Sequence[ScoredOutcome],
    costs: CostWeights = CostWeights(),
    *,
    target_base_rate: float | None = None,
) -> ThresholdDecisionSummary:
    """Out-of-fold grouped CV threshold calibration preventing in-sample and same-group leakage.

    The returned summary reports ``tau_low`` and ``tau_high`` as the per-fold medians,
    while counts, regret, coverage, selective precision, and selective recall are
    aggregated across all out-of-fold evaluations.
    """
    _validate_target_base_rate(target_base_rate)
    if not outcomes:
        return _summarize_threshold_counts(
            tau_low=0.0,
            tau_high=1.0,
            fn=0,
            fp=0,
            esc_pos=0,
            esc_neg=0,
            tp=0,
            tn=0,
            costs=costs,
            target_base_rate=target_base_rate,
        )
    group_ids = sorted({o.group_id for o in outcomes})
    fn = 0
    fp = 0
    esc_pos = 0
    esc_neg = 0
    tp = 0
    tn = 0
    fitted_lows: list[float] = []
    fitted_highs: list[float] = []
    for group_id in group_ids:
        train = [o for o in outcomes if o.group_id != group_id]
        test = [o for o in outcomes if o.group_id == group_id]
        tau_low, tau_high = fit_conditional_cost_thresholds(
            train,
            costs,
            target_base_rate=target_base_rate,
        )
        fitted_lows.append(tau_low)
        fitted_highs.append(tau_high)
        fold_fn, fold_fp, fold_esc_pos, fold_esc_neg, fold_tp, fold_tn = _count_threshold_outcomes(
            test, tau_low, tau_high
        )
        fn += fold_fn
        fp += fold_fp
        esc_pos += fold_esc_pos
        esc_neg += fold_esc_neg
        tp += fold_tp
        tn += fold_tn
    median_low = _percentile(sorted(fitted_lows), 0.5)
    median_high = _percentile(sorted(fitted_highs), 0.5)
    return _summarize_threshold_counts(
        tau_low=median_low,
        tau_high=median_high,
        fn=fn,
        fp=fp,
        esc_pos=esc_pos,
        esc_neg=esc_neg,
        tp=tp,
        tn=tn,
        costs=costs,
        target_base_rate=target_base_rate,
    )


@dataclass(frozen=True, slots=True)
class PrFileChange:
    """Single file diff-stat entry for L0 assurance baselines."""

    path: str
    additions: int
    deletions: int

    def __post_init__(self) -> None:
        if not self.path.strip():
            raise ValueError("path must be non-empty")
        if self.additions < 0 or self.deletions < 0:
            raise ValueError(
                f"additions and deletions must be >= 0, got ({self.additions}, {self.deletions})"
            )


_NUMSTAT_FIELD_COUNT: int = 3


def parse_git_numstat(numstat_text: str) -> tuple[PrFileChange, ...]:
    """Parse ``git diff --numstat`` output into ``PrFileChange`` entries.

    Handles binary ``-`` entries as ``0`` additions/deletions, ignores blank lines,
    and preserves spaces and rename expressions in paths.
    """
    changes: list[PrFileChange] = []
    for line in numstat_text.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t", 2)
        if len(parts) != _NUMSTAT_FIELD_COUNT:
            raise ValueError(f"Malformed git numstat line: {line!r}")
        raw_add, raw_del, path = parts
        additions = 0 if raw_add == "-" else int(raw_add)
        deletions = 0 if raw_del == "-" else int(raw_del)
        changes.append(PrFileChange(path=path, additions=additions, deletions=deletions))
    return tuple(changes)


def baseline_lines_changed_score(files: Sequence[PrFileChange], scale: int = 200) -> float:
    """Mandatory lines-changed baseline (Zeng et al., ISSTA 2021)."""
    if scale <= 0:
        raise ValueError(f"scale must be > 0, got {scale}")
    total_lines = sum(f.additions + f.deletions for f in files)
    return min(1.0, total_lines / scale)


def _is_test_path(path: str) -> bool:
    normalized = path.lstrip("/")
    name = normalized.rsplit("/", 1)[-1]
    return (
        normalized.startswith("tests/")
        or "/tests/" in normalized
        or name.startswith("test_")
        or name.endswith(("_test.py", ".feature"))
    )


def _is_doc_or_fixture_path(path: str) -> bool:
    normalized = path.lstrip("/")
    is_reject_fixture = (
        normalized.startswith("schemas/conformance/")
        and "/reject/" in normalized
        and normalized.endswith(".json")
    )
    return normalized.endswith(".md") or normalized.startswith("docs/") or is_reject_fixture


def _is_high_risk_path(path: str) -> bool:
    if _is_doc_or_fixture_path(path) or _is_test_path(path):
        return False
    normalized = path.lstrip("/")
    return (
        normalized.startswith(("schemas/", ".github/workflows/"))
        or normalized.startswith("domain/")
        or "/domain/" in normalized
    )


def baseline_path_rule_verdict(files: Sequence[PrFileChange]) -> tuple[Verdict, str]:
    """Deterministic L0 path-rule baseline returning (verdict, deciding_rule)."""
    has_test = any(_is_test_path(f.path) for f in files)
    has_high_risk = any(_is_high_risk_path(f.path) for f in files)
    if has_high_risk and not has_test:
        return (FAIL, "high_risk_path_without_sibling_test")
    if all(_is_doc_or_fixture_path(f.path) or _is_test_path(f.path) for f in files):
        return (PASS, "docs_fixtures_or_tests_only")
    return (ABSTAIN, "unclassified_code_change")


def pre_registration_hash(config: Mapping[str, object]) -> str:
    """Canonical deterministic SHA-256 hex digest of sorted JSON config."""
    canonical = json.dumps(config, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class PrEvalObservation:
    """Single PR-level evaluation observation for assurance measurement."""

    pr_id: str
    predicted_verdict: Verdict
    actual_defect: bool
    label_source: str

    def __post_init__(self) -> None:
        if not self.pr_id.strip():
            raise ValueError("pr_id must be non-empty")
        if self.predicted_verdict not in VERDICTS:
            raise ValueError(f"Invalid predicted_verdict: {self.predicted_verdict!r}")
        if not self.label_source.strip():
            raise ValueError("label_source must be non-empty")


@dataclass(frozen=True, slots=True)
class AssuranceCostWeights:
    """Asymmetric cost weights for TEP-12 v0 expected-cost evaluation."""

    c_fn: float = 10.0
    c_fp: float = 1.0
    c_s2: float = 2.0
    c_human: float = 5.0

    def __post_init__(self) -> None:
        for name, value in (
            ("c_fn", self.c_fn),
            ("c_fp", self.c_fp),
            ("c_s2", self.c_s2),
            ("c_human", self.c_human),
        ):
            if not math.isfinite(value) or value < 0.0:
                raise ValueError(f"{name} must be finite and >= 0, got {value}")


def _observation_cost(obs: PrEvalObservation, costs: AssuranceCostWeights) -> float:
    if obs.predicted_verdict == PASS:
        return costs.c_fn if obs.actual_defect else 0.0
    if obs.predicted_verdict == FAIL:
        return 0.0 if obs.actual_defect else costs.c_fp
    return costs.c_s2 + costs.c_human


def _mean_observation_cost(
    observations: Sequence[PrEvalObservation],
    costs: AssuranceCostWeights,
) -> float:
    return sum(_observation_cost(obs, costs) for obs in observations) / len(observations)


def pr_cluster_bootstrap_cost(
    observations: Sequence[PrEvalObservation],
    *,
    costs: AssuranceCostWeights = AssuranceCostWeights(),
    n_resamples: int = 500,
    seed: int = 42,
) -> tuple[float, float, float]:
    """Deterministic seeded PR-cluster bootstrap returning (mean_cost, ci_low_95, ci_high_95)."""
    if not observations:
        raise ValueError("observations must be non-empty")
    if n_resamples < 1:
        raise ValueError(f"n_resamples must be >= 1, got {n_resamples}")

    by_pr: dict[str, list[float]] = {}
    for obs in observations:
        by_pr.setdefault(obs.pr_id, []).append(_observation_cost(obs, costs))
    clusters = [(sum(vals), len(vals)) for _, vals in sorted(by_pr.items())]

    mean_cost = sum(total for total, _ in clusters) / len(observations)
    rng = random.Random(seed)  # noqa: S311
    n_clusters = len(clusters)
    resample_means: list[float] = []
    for _ in range(n_resamples):
        total_cost = 0.0
        total_count = 0
        for _ in range(n_clusters):
            c_cost, c_count = clusters[rng.randrange(n_clusters)]
            total_cost += c_cost
            total_count += c_count
        resample_means.append(total_cost / total_count)
    resample_means.sort()
    return (
        mean_cost,
        _percentile(resample_means, 0.025),
        _percentile(resample_means, 0.975),
    )


@dataclass(frozen=True, slots=True)
class GraduationResult:
    """Outcome of the TEP-12 v0 graduation gate against mandatory baselines."""

    graduated: bool
    reasons: tuple[str, ...]
    n_pos_prs: int
    candidate_cost: float
    lines_cost: float
    path_cost: float
    escalation_rate: float


DEFAULT_N_MIN_POSITIVE_PRS: int = 25
MIN_N_MIN_POSITIVE_PRS: int = 9


def evaluate_graduation_gate(  # noqa: PLR0913
    candidate: Sequence[PrEvalObservation],
    lines_baseline: Sequence[PrEvalObservation],
    path_baseline: Sequence[PrEvalObservation],
    *,
    costs: AssuranceCostWeights = AssuranceCostWeights(),
    n_min_prs: int = DEFAULT_N_MIN_POSITIVE_PRS,
    n_min_positive_prs: int | None = None,
    max_human_queue_rate: float = 0.20,
) -> GraduationResult:
    """Evaluate graduation criteria: power, human-queue cap, and beating both baselines."""
    if not candidate or not lines_baseline or not path_baseline:
        raise ValueError("candidate, lines_baseline, and path_baseline must be non-empty")
    effective_n_min = n_min_prs if n_min_positive_prs is None else n_min_positive_prs
    if effective_n_min < 1:
        raise ValueError(f"n_min_prs must be >= 1, got {effective_n_min}")
    _validate_unit_interval("max_human_queue_rate", max_human_queue_rate)

    n_pos_prs = len({obs.pr_id for obs in candidate if obs.actual_defect})
    escalation_rate = sum(1 for obs in candidate if obs.predicted_verdict == ABSTAIN) / len(
        candidate
    )
    candidate_cost = _mean_observation_cost(candidate, costs)
    lines_cost = _mean_observation_cost(lines_baseline, costs)
    path_cost = _mean_observation_cost(path_baseline, costs)

    reasons: list[str] = []
    if n_pos_prs < effective_n_min:
        reasons.append(f"n_pos_prs ({n_pos_prs}) < n_min_prs ({effective_n_min})")
    if escalation_rate > max_human_queue_rate:
        reasons.append(
            f"escalation_rate ({escalation_rate:.3f}) > "
            f"max_human_queue_rate ({max_human_queue_rate:.3f})"
        )
    if candidate_cost >= lines_cost:
        reasons.append(f"candidate_cost ({candidate_cost:.3f}) >= lines_cost ({lines_cost:.3f})")
    if candidate_cost >= path_cost:
        reasons.append(f"candidate_cost ({candidate_cost:.3f}) >= path_cost ({path_cost:.3f})")

    return GraduationResult(
        graduated=not reasons,
        reasons=tuple(reasons),
        n_pos_prs=n_pos_prs,
        candidate_cost=candidate_cost,
        lines_cost=lines_cost,
        path_cost=path_cost,
        escalation_rate=escalation_rate,
    )


@dataclass(frozen=True, slots=True)
class AssuranceExplanation:
    """Explainable K_3 verdict tree + deterministic audit roll for a PR."""

    pr_id: str
    verdict: Verdict
    deciding_leaf: str
    lines_changed_score: float
    path_rule_verdict: Verdict
    path_rule_reason: str
    audit_selected: bool
    audit_propensity: float
    mode: str
    config_hash: str
    review_brief: str
    n_min_positive_prs: int = DEFAULT_N_MIN_POSITIVE_PRS


def explain_pr_assurance(
    pr_id: str,
    files: Sequence[PrFileChange],
    *,
    config_hash: str,
    audit_pass_rate: float = 0.10,
    mode: str = "advisory",
    n_min_positive_prs: int = DEFAULT_N_MIN_POSITIVE_PRS,
) -> AssuranceExplanation:
    """Compute explainable K_3 verdict and deterministic SHA-256 audit roll for a PR."""
    if not pr_id.strip():
        raise ValueError("pr_id must be non-empty")
    if not config_hash.strip():
        raise ValueError("config_hash must be non-empty")
    _validate_unit_interval("audit_pass_rate", audit_pass_rate)
    if mode not in ("advisory", "enforcing"):
        raise ValueError(f"mode must be 'advisory' or 'enforcing', got {mode!r}")
    if n_min_positive_prs < MIN_N_MIN_POSITIVE_PRS:
        raise ValueError(
            f"n_min_positive_prs must be >= {MIN_N_MIN_POSITIVE_PRS}, got {n_min_positive_prs}"
        )

    lines_score = baseline_lines_changed_score(files)
    path_verdict, path_reason = baseline_path_rule_verdict(files)

    digest = hashlib.sha256(f"{pr_id}:{config_hash}".encode()).digest()
    roll = int.from_bytes(digest[:8], "big") / (1 << 64)
    audit_selected = path_verdict == PASS and roll < audit_pass_rate
    audit_propensity = audit_pass_rate if path_verdict == PASS else 0.0

    if path_verdict == FAIL:
        verdict: Verdict = FAIL
        deciding_leaf = f"path_rule:{path_reason}"
    elif path_verdict == PASS:
        if audit_selected:
            verdict = ABSTAIN
            deciding_leaf = "audit_roll:pass_sampled"
        else:
            verdict = PASS
            deciding_leaf = f"path_rule:{path_reason}"
    else:
        verdict = ABSTAIN
        deciding_leaf = f"path_rule:{path_reason}"

    review_brief = (
        f"PR {pr_id} [{mode}]: verdict={verdict} via {deciding_leaf} "
        f"(lines_score={lines_score:.2f}, files={len(files)}, audit_selected={audit_selected}, "
        f"n_min_positive_prs={n_min_positive_prs} [default: {DEFAULT_N_MIN_POSITIVE_PRS}])."
    )
    return AssuranceExplanation(
        pr_id=pr_id,
        verdict=verdict,
        deciding_leaf=deciding_leaf,
        lines_changed_score=lines_score,
        path_rule_verdict=path_verdict,
        path_rule_reason=path_reason,
        audit_selected=audit_selected,
        audit_propensity=audit_propensity,
        mode=mode,
        config_hash=config_hash,
        review_brief=review_brief,
        n_min_positive_prs=n_min_positive_prs,
    )
