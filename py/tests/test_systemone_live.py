"""@live real-system suite against a running /v1/systemone server (REQ-9, REQ-11)."""

from __future__ import annotations

import os
import statistics
import subprocess
import time
from pathlib import Path

import pytest

from tau.adapters.classifier.cue_loader import load_task_bundle, load_task_spec
from tau.adapters.classifier.onejev import OneJevClassifierAdapter
from tau.app.classify import pr as classify_pr
from tau.composition import process
from tau.contracts.classification import ClassificationResult, EvalCase
from tau.domain.classification import concise_score_label
from tau.domain.pr_classify import split_unified_diff

REPO_ROOT = Path(__file__).resolve().parents[2]


def _live_url() -> str:
    url = os.environ.get("TAU_LIVE_SYSTEMONE_URL", "").strip()
    if not url:
        pytest.skip("TAU_LIVE_SYSTEMONE_URL is not set; skipping @live tests")
    return url


def _binary_metrics(
    cases: tuple[EvalCase, ...],
    preds: list[tuple[str, float, float]],
    *,
    positive_label: str,
) -> dict[str, float]:
    tp = fp = fn = tn = 0
    brier_sum = 0.0
    bins: list[list[tuple[float, float]]] = [[] for _ in range(5)]
    latencies: list[float] = []

    for case, (pred_label, p_pos, latency_ms) in zip(cases, preds, strict=True):
        latencies.append(latency_ms)
        actual_pos = 1.0 if case.expected_label == positive_label else 0.0
        pred_pos = pred_label == positive_label
        if actual_pos == 1.0 and pred_pos:
            tp += 1
        elif actual_pos == 0.0 and pred_pos:
            fp += 1
        elif actual_pos == 1.0 and not pred_pos:
            fn += 1
        else:
            tn += 1
        brier_sum += (p_pos - actual_pos) ** 2
        bin_idx = max(0, min(4, int(p_pos * 5)))
        bins[bin_idx].append((p_pos, actual_pos))

    total = len(cases)
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    accuracy = (tp + tn) / total if total else 0.0
    brier = brier_sum / total if total else 0.0
    ece = sum(
        (len(bucket) / total)
        * abs(sum(p for p, _ in bucket) / len(bucket) - sum(y for _, y in bucket) / len(bucket))
        for bucket in bins
        if bucket
    )
    return {
        "precision": precision,
        "recall": recall,
        "accuracy": accuracy,
        "ece": ece,
        "brier": brier,
        "median_ms": statistics.median(latencies) if latencies else 0.0,
        "total_ms": sum(latencies),
    }


@pytest.mark.live
def test_live_scope_hedging_calibration() -> None:
    url = _live_url()
    loaded = load_task_spec(
        REPO_ROOT / "config" / "classifiers" / "scope_hedging.cue",
        process=process(),
        root=REPO_ROOT,
    )
    assert loaded.eval_cases
    valid_labels = ({label.name for label in loaded.labels} or {"yes", "no"}) | {
        loaded.composition.abstain_label
    }
    classifier = OneJevClassifierAdapter(base_url=url, timeout_seconds=120.0)
    preds: list[tuple[str, float, float]] = []
    for case in loaded.eval_cases:
        t0 = time.perf_counter()
        res = classifier.classify(loaded, case.input_text)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        assert res.predicted_label in valid_labels
        p_hedged = res.probabilities.get(
            "hedged", res.confidence if res.predicted_label == "hedged" else 0.0
        )
        preds.append((res.predicted_label, p_hedged, elapsed_ms))

    metrics = _binary_metrics(loaded.eval_cases, preds, positive_label="hedged")
    print(
        f"\n[LIVE scope_hedging] n={len(loaded.eval_cases)} "
        f"P={metrics['precision']:.3f} R={metrics['recall']:.3f} "
        f"Acc={metrics['accuracy']:.3f} ECE={metrics['ece']:.4f} "
        f"Brier={metrics['brier']:.4f} median={metrics['median_ms']:.1f}ms "
        f"total={metrics['total_ms']:.1f}ms"
    )
    assert len(preds) == len(loaded.eval_cases)
    assert 0.0 <= metrics["precision"] <= 1.0
    assert 0.0 <= metrics["recall"] <= 1.0


@pytest.mark.live
def test_live_screenshot_caption_multimodal() -> None:
    url = _live_url()
    loaded = load_task_spec(
        REPO_ROOT / "config" / "classifiers" / "screenshot_caption.cue",
        process=process(),
        root=REPO_ROOT,
    )
    assert loaded.eval_cases
    valid_labels = ({label.name for label in loaded.labels} or {"yes", "no"}) | {
        loaded.composition.abstain_label
    }
    classifier = OneJevClassifierAdapter(base_url=url, timeout_seconds=180.0)
    preds: list[tuple[str, float, float]] = []
    for case in loaded.eval_cases:
        assert case.image is not None
        image_path = REPO_ROOT / case.image
        assert image_path.is_file(), f"Missing image fixture: {image_path}"
        t0 = time.perf_counter()
        (res,) = classifier.classify_bundle(
            case.input_text,
            (loaded,),
            image_paths=(image_path,),
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        assert res.predicted_label in valid_labels
        p_yes = res.probabilities.get(
            "yes", res.confidence if res.predicted_label == "yes" else 0.0
        )
        preds.append((res.predicted_label, p_yes, elapsed_ms))

    metrics = _binary_metrics(loaded.eval_cases, preds, positive_label="yes")
    print(
        f"\n[LIVE screenshot_caption] n={len(loaded.eval_cases)} "
        f"P={metrics['precision']:.3f} R={metrics['recall']:.3f} "
        f"Acc={metrics['accuracy']:.3f} ECE={metrics['ece']:.4f} "
        f"Brier={metrics['brier']:.4f} median={metrics['median_ms']:.1f}ms "
        f"total={metrics['total_ms']:.1f}ms"
    )
    assert len(preds) == len(loaded.eval_cases)
    assert 0.0 <= metrics["precision"] <= 1.0
    assert 0.0 <= metrics["recall"] <= 1.0


@pytest.mark.live
def test_live_classify_pr_582_parallel() -> None:
    url = _live_url()
    diff_text = subprocess.check_output(
        ["gh", "pr", "diff", "582", "-R", "e0da/tau", "--color=never"],
        text=True,
    )
    from tau.composition import load_task_bundle

    classifier = OneJevClassifierAdapter(base_url=url, timeout_seconds=180.0)
    report = classify_pr(
        diff_text,
        pr_ref="582",
        tasks=load_task_bundle(REPO_ROOT / "config" / "classifiers" / "pr_file_review.cue"),
        classifier=classifier,
        concurrency=4,
    )
    print(
        f"\n[LIVE classify pr #582] files={len(report.decisions)} "
        f"model={report.model} elapsed={report.elapsed_ms / 1000.0:.2f}s"
    )
    for decision in report.decisions:
        print(
            f"  {decision.path}: change_kind={decision.change_kind} "
            f"needs_test={decision.needs_test} risk={decision.risk_label} "
            f"route={decision.route}"
        )
    assert len(report.decisions) == 17
    for decision in report.decisions:
        assert decision.route in ("auto", "human_review")


def _task_eval_metrics(
    cases: tuple[EvalCase, ...],
    results: list[tuple[ClassificationResult, float]],
) -> dict[str, float]:
    total = len(cases)
    if total == 0:
        return {
            "selective_precision": 0.0,
            "overall_acc": 0.0,
            "raw_acc": 0.0,
            "abstain_rate": 0.0,
            "answered": 0.0,
            "ece": 0.0,
            "brier": 0.0,
            "median_ms": 0.0,
        }
    abstained = sum(1 for _, (r, _) in zip(cases, results, strict=True) if r.abstained)
    answered = total - abstained
    correct_answered = sum(
        1
        for c, (r, _) in zip(cases, results, strict=True)
        if not r.abstained and r.predicted_label == c.expected_label
    )
    correct_raw = sum(
        1 for c, (r, _) in zip(cases, results, strict=True) if r.raw_label == c.expected_label
    )
    selective_precision = correct_answered / answered if answered > 0 else 0.0
    brier_sum = 0.0
    bins: list[list[tuple[float, float]]] = [[] for _ in range(5)]
    latencies: list[float] = []
    for c, (r, ms) in zip(cases, results, strict=True):
        latencies.append(ms)
        actual_raw_correct = 1.0 if r.raw_label == c.expected_label else 0.0
        p_top = max(r.probabilities.values()) if r.probabilities else 0.0
        p_top = max(0.0, min(1.0, p_top))
        brier_sum += (p_top - actual_raw_correct) ** 2
        bins[max(0, min(4, int(p_top * 5)))].append((p_top, actual_raw_correct))
    ece = sum(
        (len(b) / total) * abs(sum(p for p, _ in b) / len(b) - sum(y for _, y in b) / len(b))
        for b in bins
        if b
    )
    return {
        "selective_precision": selective_precision,
        "overall_acc": correct_answered / total,
        "raw_acc": correct_raw / total,
        "abstain_rate": abstained / total,
        "answered": float(answered),
        "ece": ece,
        "brier": brier_sum / total,
        "median_ms": statistics.median(latencies),
    }


def _valid_task_labels(task: object) -> set[str]:
    from tau.contracts.classification import TaskSpec

    assert isinstance(task, TaskSpec)
    if task.kind == "choice":
        base = {label.name for label in task.labels}
    elif task.kind == "noul":
        base = {"yes", "no"}
    else:
        base = {concise_score_label(level) for level in task.score_levels}
    return base | {task.composition.abstain_label}


def _assert_valid_prediction(
    task: object,
    res: ClassificationResult,
    valid_labels: set[str],
) -> None:
    from tau.contracts.classification import TaskSpec

    assert isinstance(task, TaskSpec)
    assert 0.0 <= res.confidence <= 1.0
    assert res.predicted_label in valid_labels
    if task.kind == "score":
        assert res.expected_score is not None
        assert 0.0 <= res.expected_score <= len(task.score_levels) - 1


@pytest.mark.live
def test_live_pr_file_review_held_out_eval_cases() -> None:
    url = _live_url()
    tasks = load_task_bundle(
        REPO_ROOT / "config" / "classifiers" / "pr_file_review.cue",
        process=process(),
        root=REPO_ROOT,
    )
    classifier = OneJevClassifierAdapter(base_url=url, timeout_seconds=120.0)
    for task in tasks:
        assert task.eval_cases
        valid_labels = _valid_task_labels(task)
        dev_cases = tuple(c for c in task.eval_cases if "[held-out]" not in c.notes)
        held_cases = tuple(c for c in task.eval_cases if "[held-out]" in c.notes)
        assert dev_cases and held_cases

        for split_name, split_cases in (("dev", dev_cases), ("held-out", held_cases)):
            assert len(split_cases) > 0
            preds: list[tuple[ClassificationResult, float]] = []
            for case in split_cases:
                patches = split_unified_diff(case.input_text)
                state: str | dict[str, object] = (
                    {
                        "file_path": patches[0].path,
                        "additions": patches[0].additions,
                        "deletions": patches[0].deletions,
                        "diff": patches[0].patch_text,
                    }
                    if patches
                    else case.input_text
                )
                t0 = time.perf_counter()
                (res,) = classifier.classify_bundle(state, (task,))
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                _assert_valid_prediction(task, res, valid_labels)
                preds.append((res, elapsed_ms))
            m = _task_eval_metrics(split_cases, preds)
            answered = int(m["answered"])
            print(
                f"\n[LIVE pr_file_review:{task.name}:{split_name}] n={len(split_cases)} "
                f"answered={answered}/{len(split_cases)} "
                f"SelPrec={m['selective_precision']:.3f} Acc={m['overall_acc']:.3f} "
                f"RawAcc={m['raw_acc']:.3f} Abstain={m['abstain_rate']:.3f} "
                f"ECE={m['ece']:.4f} Brier={m['brier']:.4f} "
                f"median={m['median_ms']:.1f}ms"
            )
            assert len(preds) == len(split_cases)
