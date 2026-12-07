"""Pure domain logic for summarizing CI telemetry events."""

from __future__ import annotations

from dataclasses import dataclass
from statistics import median


@dataclass(frozen=True, slots=True)
class CITelemetryEvent:
    run_id: str
    workflow: str
    job: str
    tier: str
    outcome: str
    duration_ms: int
    timestamp: str


@dataclass(frozen=True, slots=True)
class JobSummary:
    job: str
    runs: int
    pass_rate_pct: float
    median_ms: int
    max_ms: int


def summarize_events(events: list[CITelemetryEvent]) -> list[JobSummary]:
    by_job: dict[str, list[CITelemetryEvent]] = {}
    for ev in events:
        by_job.setdefault(ev.job, []).append(ev)

    summaries: list[JobSummary] = []
    for job in sorted(by_job):
        items = by_job[job]
        durations = [i.duration_ms for i in items]
        passed = sum(1 for i in items if i.outcome == "success")
        summaries.append(
            JobSummary(
                job=job,
                runs=len(items),
                pass_rate_pct=round((passed / len(items)) * 100.0, 1),
                median_ms=int(median(durations)),
                max_ms=max(durations),
            )
        )
    return summaries


def render_summary_table(summaries: list[JobSummary]) -> str:
    if not summaries:
        return "No CI telemetry artifacts found yet."
    lines = [
        "Job | Runs | Pass % | Median (ms) | Max (ms)",
        "--- | ---: | -----: | ----------: | -------:",
    ]
    for s in summaries:
        lines.append(f"{s.job} | {s.runs} | {s.pass_rate_pct:.1f}% | {s.median_ms} | {s.max_ms}")
    return "\n".join(lines)
