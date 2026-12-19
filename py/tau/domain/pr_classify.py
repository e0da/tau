"""Pure domain logic for per-file PR diff classification and human-review routing (#583, REQ-11).

Zero I/O: unified diff splitting, 3-question PR review task specs, routing decisions,
and deterministic Markdown table rendering.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from tau.contracts.classification import (
    ClassificationResult,
    CompositionConfig,
    LabelSpec,
    NoulCriteria,
    TaskSpec,
)

ReviewRoute = Literal["auto", "human_review"]

HIGH_RISK_SCORE_THRESHOLD = 2.0
_MIN_DIFF_HEADER_TOKENS = 4
_NOUL_YES_THRESHOLD = 0.5


@dataclass(frozen=True)
class FilePatch:
    """One file's unified diff slice."""

    path: str
    patch_text: str
    additions: int
    deletions: int
    is_test_file: bool


@dataclass(frozen=True)
class FileReviewDecision:
    """Aggregated classification and routing decision for one changed file."""

    path: str
    change_kind: str
    needs_test: bool
    needs_test_p_yes: float
    risk_label: str
    risk_score: float
    min_confidence: float
    route: ReviewRoute
    reasons: tuple[str, ...]
    results: tuple[ClassificationResult, ...]


def is_test_path(path: str) -> bool:
    """Return True when path refers to an automated test file."""
    lower = path.lower()
    parts = lower.split("/")
    filename = parts[-1] if parts else lower
    if any(part in ("test", "tests", "__tests__") for part in parts[:-1]):
        return True
    return (
        filename.startswith("test_")
        or filename.endswith("_test.py")
        or filename.endswith("_test.exs")
        or filename.endswith("_test.rs")
        or ".test." in filename
        or ".spec." in filename
    )


def split_unified_diff(diff_text: str) -> tuple[FilePatch, ...]:
    """Split a unified git diff into ordered per-file patches."""
    if not diff_text.strip():
        return ()
    chunks: list[list[str]] = []
    current: list[str] = []
    for line in diff_text.splitlines(keepends=True):
        if line.startswith("diff --git "):
            if current:
                chunks.append(current)
            current = [line]
        elif current:
            current.append(line)
    if current:
        chunks.append(current)

    patches: list[FilePatch] = []
    for lines in chunks:
        header = lines[0].strip()
        tokens = header.split()
        raw_path = tokens[-1] if len(tokens) >= _MIN_DIFF_HEADER_TOKENS else "unknown"
        path = raw_path[2:] if raw_path.startswith("b/") else raw_path
        additions = sum(
            1 for line in lines[1:] if line.startswith("+") and not line.startswith("+++")
        )
        deletions = sum(
            1 for line in lines[1:] if line.startswith("-") and not line.startswith("---")
        )
        patches.append(
            FilePatch(
                path=path,
                patch_text="".join(lines),
                additions=additions,
                deletions=deletions,
                is_test_file=is_test_path(path),
            )
        )
    return tuple(patches)


def build_pr_file_review_tasks() -> tuple[TaskSpec, ...]:
    """Return the canonical 3-question PR file review bundle (change_kind, needs_test, risk)."""
    comp = CompositionConfig(
        temperature=1.0,
        min_confidence=0.60,
        abstain_label="abstain",
        route_threshold=0.75,
    )
    return (
        TaskSpec(
            name="change_kind",
            description="Classify the primary kind of change in this file patch.",
            kind="choice",
            instructions="Classify the primary kind of change in this unified diff file patch.",
            labels=(
                LabelSpec("feature", "Adds new user-facing or system functionality."),
                LabelSpec("bugfix", "Fixes a defect, regression, or incorrect behavior."),
                LabelSpec("refactor", "Restructures existing code without changing behavior."),
                LabelSpec("test", "Adds or updates automated tests or test fixtures."),
                LabelSpec("docs", "Updates documentation, specs, models, or comments."),
                LabelSpec("config", "Updates configuration, schemas, build files, or tooling."),
            ),
            composition=comp,
        ),
        TaskSpec(
            name="needs_test",
            description="Determine whether this file patch requires automated tests.",
            kind="noul",
            instructions=(
                "This file change introduces or alters runtime behavior that requires "
                "automated tests."
            ),
            noul_criteria=NoulCriteria(
                true=(
                    "The patch adds or modifies executable runtime logic, edge cases, or error "
                    "handling that should be covered by automated tests."
                ),
                false=(
                    "The patch only touches documentation, comments, static config, or tests "
                    "themselves."
                ),
            ),
            composition=comp,
        ),
        TaskSpec(
            name="risk",
            description="Assess the review risk level of this file patch.",
            kind="score",
            instructions="Rate the review risk of this file patch from low to critical.",
            score_levels=("low", "moderate", "high", "critical"),
            composition=comp,
        ),
    )


def route_file_review(
    patch: FilePatch,
    results: tuple[ClassificationResult, ...],
    *,
    has_test_changes_in_pr: bool,
    min_confidence: float = 0.60,
) -> FileReviewDecision:
    """Route a classified file patch to auto or human_review with explicit reasons."""
    by_name = {res.task_name: res for res in results}
    change_res = by_name.get("change_kind")
    needs_res = by_name.get("needs_test")
    risk_res = by_name.get("risk")

    change_kind = change_res.predicted_label if change_res is not None else "unknown"
    needs_p_yes = (
        needs_res.p_yes
        if needs_res is not None and needs_res.p_yes is not None
        else (1.0 if needs_res is not None and needs_res.predicted_label == "yes" else 0.0)
    )
    needs_test = needs_p_yes >= _NOUL_YES_THRESHOLD
    risk_label = risk_res.predicted_label if risk_res is not None else "unknown"
    risk_score = (
        risk_res.expected_score
        if risk_res is not None and risk_res.expected_score is not None
        else 0.0
    )
    min_conf = min((res.confidence for res in results), default=0.0)

    reasons: list[str] = []
    for res in results:
        if res.abstained:
            reasons.append(f"{res.task_name}:abstained")
        elif res.confidence < min_confidence:
            reasons.append(f"{res.task_name}:low_confidence({res.confidence:.2f})")
    if risk_score >= HIGH_RISK_SCORE_THRESHOLD or risk_label in ("high", "critical"):
        reasons.append(f"risk:high({risk_score:.2f})")
    if needs_test and not patch.is_test_file and not has_test_changes_in_pr:
        reasons.append("needs_test:missing_pr_tests")

    route: ReviewRoute = "human_review" if reasons else "auto"
    return FileReviewDecision(
        path=patch.path,
        change_kind=change_kind,
        needs_test=needs_test,
        needs_test_p_yes=needs_p_yes,
        risk_label=risk_label,
        risk_score=risk_score,
        min_confidence=min_conf,
        route=route,
        reasons=tuple(reasons),
        results=results,
    )


def format_pr_review_table(
    decisions: tuple[FileReviewDecision, ...],
    *,
    model: str,
    elapsed_ms: float,
    concurrency: int,
) -> str:
    """Render a deterministic Markdown table of per-file classification and routing outcomes."""
    lines = [
        "| File | Change Kind | Needs Test | Risk | Confidence | Route | Reasons |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for dec in decisions:
        needs_str = f"{'yes' if dec.needs_test else 'no'} ({dec.needs_test_p_yes:.2f})"
        risk_str = f"{dec.risk_label} ({dec.risk_score:.2f})"
        reasons_str = ", ".join(dec.reasons) if dec.reasons else "-"
        lines.append(
            f"| `{dec.path}` | {dec.change_kind} | {needs_str} | {risk_str} "
            f"| {dec.min_confidence:.2f} | **{dec.route}** | {reasons_str} |"
        )
    routed = sum(1 for dec in decisions if dec.route == "human_review")
    lines.append("")
    lines.append(
        f"Summary: {len(decisions)} file(s), {routed} routed to human_review, "
        f"model={model or 'unknown'}, concurrency={concurrency}, elapsed={elapsed_ms:.1f}ms"
    )
    return "\n".join(lines)
