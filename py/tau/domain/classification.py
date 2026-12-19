"""Pure domain logic for declarative classification (#507).

Zero I/O: temperature scaling, abstention soundness, fallback routing,
precision/recall calibration scoring, and deterministic cache keys.
"""

from __future__ import annotations

import hashlib
import math
import re

from tau.contracts.classification import (
    CacheKey,
    CacheScope,
    CalibrationReport,
    ClassificationResult,
    CompositionConfig,
    EvalCase,
    TaskSpec,
)

_PRIVATE_SCOPE_RE = re.compile(r"^private:[a-z0-9][a-z0-9_-]*$")
_NOUL_YES_THRESHOLD = 0.5


def validate_cache_scope(raw: str) -> CacheScope:
    """Validate and return a CacheScope (public | private:<ring> | principal)."""
    if raw in ("public", "principal") or _PRIVATE_SCOPE_RE.match(raw):
        return CacheScope(value=raw)
    msg = f"invalid cache_scope {raw!r}: expected 'public', 'private:<ring>', or 'principal'"
    raise ValueError(msg)


def hash_text(text: str) -> str:
    """Return deterministic SHA-256 hex digest for text."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def make_cache_key(
    content_hash: str,
    rule_hash: str,
    cache_scope: CacheScope,
    *,
    model: str = "",
    quant: str = "",
    server_build: str = "",
) -> CacheKey:
    """Build a validated deterministic CacheKey."""
    if not content_hash or not rule_hash:
        raise ValueError("content_hash and rule_hash must be non-empty")
    validated_scope = validate_cache_scope(cache_scope.value)
    return CacheKey(
        content_hash=content_hash,
        rule_hash=rule_hash,
        cache_scope=validated_scope,
        model=model,
        quant=quant,
        server_build=server_build,
    )


def scale_logits_to_probs(logits: dict[str, float], temperature: float = 1.0) -> dict[str, float]:
    """Apply temperature scaling and numerically stable softmax to label logits."""
    if temperature <= 0:
        raise ValueError(f"temperature must be > 0, got {temperature}")
    if not logits:
        raise ValueError("logits must not be empty")
    scaled = {label: value / temperature for label, value in logits.items()}
    max_logit = max(scaled.values())
    exps = {label: math.exp(value - max_logit) for label, value in scaled.items()}
    total = sum(exps.values())
    return {label: value / total for label, value in exps.items()}


def decide_classification(
    task_name: str,
    probabilities: dict[str, float],
    composition: CompositionConfig,
    *,
    model: str = "",
) -> ClassificationResult:
    """Apply abstention and fallback routing invariants to a probability distribution.

    Invariants (model-0014-classifier-ladder):
      - abstained <=> max_prob < min_confidence
      - abstained => predicted_label == abstain_label
      - fallback_delegated <=> max_prob < route_threshold
    """
    if not probabilities:
        raise ValueError("probabilities must not be empty")
    best_label, max_prob = max(probabilities.items(), key=lambda item: item[1])
    abstained = max_prob < composition.min_confidence
    predicted = composition.abstain_label if abstained else best_label
    fallback_delegated = should_delegate_fallback(max_prob, composition.route_threshold)
    return ClassificationResult(
        task_name=task_name,
        predicted_label=predicted,
        confidence=max_prob,
        abstained=abstained,
        probabilities=dict(probabilities),
        fallback_delegated=fallback_delegated,
        model=model,
        raw_label=best_label,
    )


def choice_confidence(probabilities: dict[str, float]) -> float:
    """Compute TypeSafe uniform-rescaled confidence for choice: (max(p) - 1/k) / (1 - 1/k)."""
    if not probabilities:
        raise ValueError("probabilities must not be empty")
    k = len(probabilities)
    if k == 1:
        return 1.0
    max_p = max(probabilities.values())
    uniform = 1.0 / k
    return max(0.0, min(1.0, (max_p - uniform) / (1.0 - uniform)))


def _ordered_score_probs(probabilities: dict[str, float]) -> list[float]:
    if all(key.isdigit() for key in probabilities):
        return [probabilities[key] for key in sorted(probabilities, key=int)]
    return list(probabilities.values())


def concise_score_label(raw: str) -> str:
    """Extract the concise level name before ':' from a score level rubric string."""
    head = raw.split(":", 1)[0].strip()
    return head or raw


def score_confidence(probabilities: dict[str, float]) -> float:
    """Compute TypeSafe center-MAD confidence for score: 1 - sum(p_i * |i - mode|) / uniform_mad."""
    if not probabilities:
        raise ValueError("probabilities must not be empty")
    k = len(probabilities)
    if k == 1:
        return 1.0
    ordered = _ordered_score_probs(probabilities)
    mode = max(range(k), key=lambda idx: ordered[idx])
    mad = sum(ordered[idx] * abs(idx - mode) for idx in range(k))
    center = (k - 1) / 2.0
    uniform_mad = sum(abs(idx - center) for idx in range(k)) / k
    return max(0.0, min(1.0, 1.0 - mad / uniform_mad))


def noul_confidence(p_yes: float) -> float:
    """Compute confidence for noul binary probability: max(p_yes, 1 - p_yes)."""
    if not 0.0 <= p_yes <= 1.0:
        raise ValueError(f"p_yes must be in [0.0, 1.0], got {p_yes}")
    return max(p_yes, 1.0 - p_yes)


def decide_choice(
    task_name: str,
    probabilities: dict[str, float],
    composition: CompositionConfig,
    *,
    model: str = "",
) -> ClassificationResult:
    """Apply abstention and fallback routing to a choice distribution."""
    if not probabilities:
        raise ValueError("probabilities must not be empty")
    best_label, _ = max(probabilities.items(), key=lambda item: item[1])
    conf = choice_confidence(probabilities)
    abstained = conf < composition.min_confidence
    predicted = composition.abstain_label if abstained else best_label
    return ClassificationResult(
        task_name=task_name,
        predicted_label=predicted,
        confidence=conf,
        abstained=abstained,
        probabilities=dict(probabilities),
        fallback_delegated=should_delegate_fallback(conf, composition.route_threshold),
        model=model,
        raw_label=best_label,
        kind="choice",
        question_id=task_name,
    )


def decide_noul(
    task_name: str,
    p_yes: float,
    composition: CompositionConfig,
    *,
    model: str = "",
    labels: tuple[str, str] = ("yes", "no"),
) -> ClassificationResult:
    """Apply abstention and fallback routing to a noul probability p_yes in [0, 1]."""
    yes_label, no_label = labels
    conf = noul_confidence(p_yes)
    probs = {yes_label: p_yes, no_label: 1.0 - p_yes}
    best_label = yes_label if p_yes >= _NOUL_YES_THRESHOLD else no_label
    abstained = conf < composition.min_confidence
    predicted = composition.abstain_label if abstained else best_label
    return ClassificationResult(
        task_name=task_name,
        predicted_label=predicted,
        confidence=conf,
        abstained=abstained,
        probabilities=probs,
        fallback_delegated=should_delegate_fallback(conf, composition.route_threshold),
        model=model,
        raw_label=best_label,
        kind="noul",
        p_yes=p_yes,
        question_id=task_name,
    )


def decide_score(
    task_name: str,
    probabilities: dict[str, float],
    composition: CompositionConfig,
    *,
    expected_score: float | None = None,
    legend: dict[str, str] | None = None,
    model: str = "",
) -> ClassificationResult:
    """Apply abstention and fallback routing to a score distribution."""
    if not probabilities:
        raise ValueError("probabilities must not be empty")
    conf = score_confidence(probabilities)
    best_key, _ = max(probabilities.items(), key=lambda item: item[1])
    level_legend = dict(legend) if legend else {}
    best_label = concise_score_label(level_legend.get(best_key, best_key))
    computed_expected = (
        expected_score
        if expected_score is not None
        else sum(float(idx) * p for idx, p in enumerate(_ordered_score_probs(probabilities)))
    )
    abstained = conf < composition.min_confidence
    predicted = composition.abstain_label if abstained else best_label
    return ClassificationResult(
        task_name=task_name,
        predicted_label=predicted,
        confidence=conf,
        abstained=abstained,
        probabilities=dict(probabilities),
        fallback_delegated=should_delegate_fallback(conf, composition.route_threshold),
        model=model,
        raw_label=best_label,
        kind="score",
        expected_score=computed_expected,
        legend=level_legend,
        question_id=task_name,
    )


def should_delegate_fallback(confidence: float, route_threshold: float) -> bool:
    """Return True iff primary confidence is strictly below route_threshold."""
    return confidence < route_threshold


def score_calibration(
    task: TaskSpec,
    cases: tuple[EvalCase, ...],
    predictions: tuple[ClassificationResult, ...],
    *,
    positive_label: str = "violation",
    precision_bar: float = 0.95,
    recall_bar: float = 0.95,
) -> CalibrationReport:
    """Score precision and recall over labeled EvalCases."""
    if len(cases) != len(predictions):
        raise ValueError("cases and predictions must have equal length")
    tp = fp = fn = abstained_count = 0
    for case, pred in zip(cases, predictions, strict=True):
        if pred.abstained:
            abstained_count += 1
            if case.expected_label == positive_label:
                fn += 1
            continue
        is_pos_pred = pred.predicted_label == positive_label
        is_pos_true = case.expected_label == positive_label
        if is_pos_pred and is_pos_true:
            tp += 1
        elif is_pos_pred and not is_pos_true:
            fp += 1
        elif not is_pos_pred and is_pos_true:
            fn += 1
    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    calibrated = len(cases) > 0 and precision >= precision_bar and recall >= recall_bar
    return CalibrationReport(
        task_name=task.name,
        positive_label=positive_label,
        total=len(cases),
        true_positives=tp,
        false_positives=fp,
        false_negatives=fn,
        abstained_count=abstained_count,
        precision=precision,
        recall=recall,
        calibrated=calibrated,
    )
