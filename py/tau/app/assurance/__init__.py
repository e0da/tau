"""Transport-agnostic assurance actions (assurance.explain, assurance.status)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from tau.contracts.assurance import AssuranceLedger
from tau.contracts.process import Process, ProcessError
from tau.domain.assurance_loop import (
    DEFAULT_MIN_POSITIVE_SAMPLES,
    CalibrationMetrics,
    GraduationCriteria,
    GraduationDecision,
    compute_calibration_metrics,
    evaluate_graduation,
    ingest_truth_labels,
)
from tau.domain.decision_graph import (
    DEFAULT_N_MIN_POSITIVE_PRS,
    AssuranceExplanation,
    PrFileChange,
    explain_pr_assurance,
    parse_git_numstat,
    pre_registration_hash,
)


@dataclass(frozen=True, slots=True)
class AssuranceStatus:
    """Read-only calibration and graduation status derived from the assurance ledger."""

    truth_label_count: int
    raw_truth_label_count: int
    duplicate_truth_label_count: int
    truth_label_kinds: tuple[str, ...]
    evaluation_count: int
    metrics: CalibrationMetrics
    decision: GraduationDecision
    config_hash: str
    out_of_time_verified: bool
    criteria: GraduationCriteria


def explain(  # noqa: PLR0913
    pr_id: str,
    files: Sequence[PrFileChange] = (),
    *,
    base: str | None = None,
    head: str = "HEAD",
    cwd: Path | None = None,
    config_hash: str | None = None,
    audit_pass_rate: float = 0.10,
    mode: str = "advisory",
    n_min_positive_prs: int = DEFAULT_N_MIN_POSITIVE_PRS,
    process: Process,
) -> AssuranceExplanation:
    """Explain the TEP-12 v0 K_3 assurance verdict for a PR."""
    if base is None and not files:
        raise ValueError("At least one of --file or --base must be provided")

    resolved_files: tuple[PrFileChange, ...] = tuple(files)
    if base is not None:
        try:
            done = process.run(("git", "diff", "--numstat", f"{base}..{head}"), cwd=cwd).checked()
        except ProcessError as err:
            raise ValueError(f"git diff failed: {err}") from err
        resolved_files = (*parse_git_numstat(done.out), *resolved_files)

    resolved_hash = (
        config_hash
        if config_hash is not None
        else pre_registration_hash(
            {
                "audit_pass_rate": audit_pass_rate,
                "mode": mode,
                "n_min_positive_prs": n_min_positive_prs,
            }
        )
    )
    return explain_pr_assurance(
        pr_id,
        resolved_files,
        config_hash=resolved_hash,
        audit_pass_rate=audit_pass_rate,
        mode=mode,
        n_min_positive_prs=n_min_positive_prs,
    )


def status(  # noqa: PLR0913
    *,
    ledger: AssuranceLedger,
    config_hash: str = "",
    out_of_time_verified: bool = False,
    min_positive_samples: int = DEFAULT_MIN_POSITIVE_SAMPLES,
    max_false_negative_rate: float = 0.10,
    max_abstain_rate: float = 0.20,
    min_precision: float = 0.50,
    require_out_of_time: bool = True,
) -> AssuranceStatus:
    """Compute read-only calibration metrics and graduation status from the assurance ledger."""
    criteria = GraduationCriteria(
        min_positive_samples=min_positive_samples,
        max_false_negative_rate=max_false_negative_rate,
        max_abstain_rate=max_abstain_rate,
        min_precision=min_precision,
        require_out_of_time=require_out_of_time,
    )
    raw_labels = ledger.load_truth_labels()
    ingestion = ingest_truth_labels(raw_labels)
    kinds = tuple(sorted({event.kind for event in ingestion.events}, key=lambda k: k.value))
    evaluations = ledger.load_evaluations()
    metrics = compute_calibration_metrics(evaluations)
    decision = evaluate_graduation(
        metrics,
        criteria=criteria,
        config_hash=config_hash,
        out_of_time_verified=out_of_time_verified,
        truth_label_kinds=kinds,
    )
    return AssuranceStatus(
        truth_label_count=len(ingestion.events),
        raw_truth_label_count=len(raw_labels),
        duplicate_truth_label_count=ingestion.duplicate_count,
        truth_label_kinds=tuple(kind.value for kind in kinds),
        evaluation_count=len(evaluations),
        metrics=metrics,
        decision=decision,
        config_hash=config_hash,
        out_of_time_verified=out_of_time_verified,
        criteria=criteria,
    )
