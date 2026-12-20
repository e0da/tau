"""Pure domain model for PR provenance and derived flow reports (#637)."""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, cast

from tau.domain.journal import build_journal_record, is_valid_visibility, record_subject

PR_PROVENANCE_KIND = "pr_record"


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
    """Convert a PRProvenanceRecord into a canonical `#JournalRecord` envelope."""
    return build_journal_record(
        kind=PR_PROVENANCE_KIND,
        repo=record.repo,
        external_id=f"{record.repo}#{record.pr_number}",
        visibility=record.visibility,
        observed_at=record.recorded_at or None,
        source_updated_at=record.recorded_at or None,
        payload={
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
    )


def _is_valid_cycle_time(val: object) -> bool:
    return (
        isinstance(val, (int, float))
        and not isinstance(val, bool)
        and math.isfinite(val)
        and val >= 0.0
    )


def _parse_pr_provenance_row(
    entry: Mapping[str, Any],
    row: Mapping[str, Any],
) -> PRProvenanceRecord | None:
    subject = record_subject(entry)
    rec_repo = row.get("repo")
    pr_number = row.get("pr_number")
    merged = row.get("merged")
    cycle_raw = row.get("cycle_time_seconds")
    rework_raw = row.get("rework_count", 0)
    vis_raw = row.get(
        "visibility",
        subject.get("visibility") if subject is not None else entry.get("visibility", "public"),
    )
    valid = (
        isinstance(rec_repo, str)
        and bool(rec_repo)
        and isinstance(pr_number, int)
        and not isinstance(pr_number, bool)
        and pr_number >= 1
        and isinstance(merged, bool)
        and _is_valid_cycle_time(cycle_raw)
        and isinstance(rework_raw, int)
        and not isinstance(rework_raw, bool)
        and rework_raw >= 0
        and isinstance(vis_raw, str)
        and is_valid_visibility(vis_raw)
    )
    if not valid:
        return None
    return PRProvenanceRecord(
        repo=cast(str, rec_repo),
        pr_number=cast(int, pr_number),
        author=str(row.get("author", "")),
        agent=str(row.get("agent", "")),
        model=str(row.get("model", "")),
        head_sha=str(row.get("head_sha", "")),
        base_branch=str(row.get("base_branch", "main")),
        merged=cast(bool, merged),
        cycle_time_seconds=float(cast(float, cycle_raw)),
        rework_count=cast(int, rework_raw),
        recorded_at=str(row.get("recorded_at", "")),
        visibility=cast(str, vis_raw),
    )


def journal_records_to_pr_provenance(
    records: Sequence[Mapping[str, Any]],
    *,
    repo: str | None = None,
) -> tuple[PRProvenanceRecord, ...]:
    """Decode PRProvenanceRecords from raw journal query results, skipping malformed entries."""
    parsed: list[PRProvenanceRecord] = []
    for entry in records:
        subject = record_subject(entry)
        entry_kind = subject.get("kind") if subject is not None else entry.get("kind")
        if entry_kind != PR_PROVENANCE_KIND:
            continue
        payload = entry.get("payload")
        if not isinstance(payload, Mapping):
            continue
        record = _parse_pr_provenance_row(entry, cast(Mapping[str, Any], payload))
        if record is None:
            continue
        if repo is not None and record.repo != repo:
            continue
        parsed.append(record)
    return tuple(parsed)


def compute_flow_report(
    records: Sequence[PRProvenanceRecord],
    *,
    repo: str,
) -> FlowReport:
    """Compute a derived FlowReport from PR provenance records, folding multi-SHA revisions."""
    latest_by_pr: dict[tuple[str, int], tuple[tuple[str, int], PRProvenanceRecord]] = {}
    for idx, rec in enumerate(records):
        if rec.repo != repo:
            continue
        key = (rec.repo, rec.pr_number)
        rev_key = (rec.recorded_at, idx)
        existing = latest_by_pr.get(key)
        if existing is None or rev_key >= existing[0]:
            latest_by_pr[key] = (rev_key, rec)

    folded = [item[1] for item in latest_by_pr.values()]
    total = len(folded)
    merged = sum(1 for r in folded if r.merged)
    mean_cycle = (sum(r.cycle_time_seconds for r in folded) / total) if total else 0.0
    total_rework = sum(r.rework_count for r in folded)
    agent_counts = tuple(sorted(Counter(r.agent for r in folded if r.agent).items()))
    model_counts = tuple(sorted(Counter(r.model for r in folded if r.model).items()))
    return FlowReport(
        repo=repo,
        total_prs=total,
        merged_prs=merged,
        mean_cycle_time_seconds=round(mean_cycle, 2),
        total_rework=total_rework,
        by_agent=agent_counts,
        by_model=model_counts,
    )


def _escape_md_cell(value: str) -> str:
    """Escape Markdown table, code-span, newline, and HTML metacharacters."""
    return (
        value.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace("|", "\\|")
        .replace("`", "\\`")
        .replace("\r", " ")
        .replace("\n", " ")
    )


def render_flow_summary_markdown(report: FlowReport) -> str:
    """Render a FlowReport as a GitHub Actions Job Summary Markdown document."""
    safe_repo = _escape_md_cell(report.repo)
    lines = [
        f"## PR Flow Report (`{safe_repo}`)",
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
            lines.append(f"| {_escape_md_cell(agent)} | {count} |")
    if report.by_model:
        lines.extend(["", "### By Model", "", "| Model | PRs |", "| --- | ---: |"])
        for model, count in report.by_model:
            lines.append(f"| {_escape_md_cell(model)} | {count} |")
    return "\n".join(lines) + "\n"
