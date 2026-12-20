"""Pure domain model for PR provenance and derived flow reports (#637)."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, cast

PR_PROVENANCE_KIND = "pr_provenance"


@dataclass(frozen=True, slots=True)
class PRProvenanceRecord:
    """Immutable provenance record for a pull request."""

    repo: str
    pr_number: int
    author: str
    agent: str
    model: str
    head_sha: str
    base_branch: str
    merged: bool
    cycle_time_seconds: float
    rework_count: int
    recorded_at: str
    visibility: str = "public"


@dataclass(frozen=True, slots=True)
class FlowReport:
    """Derived delivery flow report aggregated from PR provenance records."""

    repo: str
    total_prs: int
    merged_prs: int
    mean_cycle_time_seconds: float
    total_rework: int
    by_agent: tuple[tuple[str, int], ...]
    by_model: tuple[tuple[str, int], ...]


def pr_provenance_to_journal_record(record: PRProvenanceRecord) -> dict[str, Any]:
    """Convert a PRProvenanceRecord into a canonical journal record envelope."""
    return {
        "kind": PR_PROVENANCE_KIND,
        "subject_id": f"{record.repo}#{record.pr_number}",
        "idempotency_key": f"pr_prov:{record.repo}#{record.pr_number}:{record.head_sha}",
        "visibility": record.visibility,
        "payload": {
            "repo": record.repo,
            "pr_number": record.pr_number,
            "author": record.author,
            "agent": record.agent,
            "model": record.model,
            "head_sha": record.head_sha,
            "base_branch": record.base_branch,
            "merged": record.merged,
            "cycle_time_seconds": record.cycle_time_seconds,
            "rework_count": record.rework_count,
            "recorded_at": record.recorded_at,
            "visibility": record.visibility,
        },
    }


def journal_records_to_pr_provenance(
    records: Sequence[Mapping[str, Any]],
    *,
    repo: str | None = None,
) -> tuple[PRProvenanceRecord, ...]:
    """Decode PRProvenanceRecords from raw journal query results."""
    parsed: list[PRProvenanceRecord] = []
    for entry in records:
        if entry.get("kind") != PR_PROVENANCE_KIND:
            continue
        payload = entry.get("payload")
        if not isinstance(payload, Mapping):
            continue
        row = cast(Mapping[str, Any], payload)
        rec_repo = str(row.get("repo", ""))
        if repo is not None and rec_repo != repo:
            continue
        parsed.append(
            PRProvenanceRecord(
                repo=rec_repo,
                pr_number=int(row["pr_number"]),
                author=str(row.get("author", "")),
                agent=str(row.get("agent", "")),
                model=str(row.get("model", "")),
                head_sha=str(row.get("head_sha", "")),
                base_branch=str(row.get("base_branch", "main")),
                merged=bool(row.get("merged", False)),
                cycle_time_seconds=float(row.get("cycle_time_seconds", 0.0)),
                rework_count=int(row.get("rework_count", 0)),
                recorded_at=str(row.get("recorded_at", "")),
                visibility=str(row.get("visibility", entry.get("visibility", "public"))),
            )
        )
    return tuple(parsed)


def compute_flow_report(
    records: Sequence[PRProvenanceRecord],
    *,
    repo: str,
) -> FlowReport:
    """Compute a derived FlowReport from PR provenance records."""
    filtered = [r for r in records if r.repo == repo]
    total = len(filtered)
    merged = sum(1 for r in filtered if r.merged)
    mean_cycle = (sum(r.cycle_time_seconds for r in filtered) / total) if total else 0.0
    total_rework = sum(r.rework_count for r in filtered)
    agent_counts = tuple(sorted(Counter(r.agent for r in filtered if r.agent).items()))
    model_counts = tuple(sorted(Counter(r.model for r in filtered if r.model).items()))
    return FlowReport(
        repo=repo,
        total_prs=total,
        merged_prs=merged,
        mean_cycle_time_seconds=round(mean_cycle, 2),
        total_rework=total_rework,
        by_agent=agent_counts,
        by_model=model_counts,
    )


def render_flow_summary_markdown(report: FlowReport) -> str:
    """Render a FlowReport as a GitHub Actions Job Summary Markdown document."""
    lines = [
        f"## PR Flow Report (`{report.repo}`)",
        "",
        "| Metric | Value |",
        "| --- | ---: |",
        f"| Total PRs | {report.total_prs} |",
        f"| Merged PRs | {report.merged_prs} |",
        f"| Mean Cycle Time (s) | {report.mean_cycle_time_seconds:.2f} |",
        f"| Total Rework | {report.total_rework} |",
    ]
    if report.by_agent:
        lines.extend(["", "### By Agent", "", "| Agent | PRs |", "| --- | ---: |"])
        for agent, count in report.by_agent:
            lines.append(f"| {agent} | {count} |")
    if report.by_model:
        lines.extend(["", "### By Model", "", "| Model | PRs |", "| --- | ---: |"])
        for model, count in report.by_model:
            lines.append(f"| {model} | {count} |")
    return "\n".join(lines) + "\n"
