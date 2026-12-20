"""Transport-agnostic assurance actions (assurance.explain)."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from tau.contracts.process import Process, ProcessError
from tau.domain.decision_graph import (
    DEFAULT_N_MIN_POSITIVE_PRS,
    AssuranceExplanation,
    PrFileChange,
    explain_pr_assurance,
    parse_git_numstat,
    pre_registration_hash,
)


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
