"""Pure per-test duration budget, JSONL record formatting, and trend statistics."""

from __future__ import annotations

import json
import math
import statistics
from collections.abc import Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from typing import cast

DEFAULT_SHOWN = 10
DEFAULT_STATS_RUNS = 20
DEFAULT_STATS_SHOWN = 20
_TRUTHY_FLAGS = frozenset({"1", "true", "yes", "on"})
_FALSY_FLAGS = frozenset({"0", "false", "no", "off"})


@dataclass(frozen=True, slots=True)
class DurationRecord:
    """One recorded test execution duration for JSONL logging."""

    run: str
    at: str
    test: str
    seconds: float
    outcome: str


@dataclass(frozen=True, slots=True)
class DurationBudgetReport:
    """Slowest tests and any tests exceeding the configured per-test budget."""

    slowest: tuple[tuple[str, float], ...]
    over_budget: tuple[tuple[str, float], ...]
    budget_seconds: float | None


@dataclass(frozen=True, slots=True)
class TestDurationStat:
    """Aggregated duration statistics for one test across recent runs."""

    test: str
    median_seconds: float
    max_seconds: float
    last_seconds: float
    runs: int


def parse_budget(raw: str | None) -> float | None:
    """Parse an opt-in positive per-test wall-clock budget in seconds."""
    if raw is None or not raw.strip():
        return None
    value = float(raw.strip())
    if not math.isfinite(value) or value <= 0.0:
        raise ValueError(f"test duration budget must be a positive finite number, got {raw!r}")
    return value


def parse_positive_int(raw: str | None, *, default: int) -> int:
    """Parse a positive integer setting or return the default when unset."""
    if raw is None or not raw.strip():
        return default
    value = int(raw.strip())
    if value <= 0:
        raise ValueError(f"setting must be a positive integer, got {raw!r}")
    return value


def parse_flag(raw: str | None, *, default: bool = False) -> bool:
    """Parse a boolean setting from env/ini text or return default when unset."""
    if raw is None or not raw.strip():
        return default
    normalized = raw.strip().lower()
    if normalized in _TRUTHY_FLAGS:
        return True
    if normalized in _FALSY_FLAGS:
        return False
    raise ValueError(f"setting must be a boolean flag (true/false/yes/no/on/off/1/0), got {raw!r}")


def evaluate_durations(
    durations: Mapping[str, float],
    *,
    budget_seconds: float | None = None,
    shown: int = DEFAULT_SHOWN,
) -> DurationBudgetReport:
    """Rank tests slowest-first and collect any tests strictly over budget."""
    ordered = sorted(durations.items(), key=lambda item: (-item[1], item[0]))
    slowest = tuple(ordered[:shown])
    over_budget = (
        tuple((test, took) for test, took in ordered if took > budget_seconds)
        if budget_seconds is not None
        else ()
    )
    return DurationBudgetReport(
        slowest=slowest,
        over_budget=over_budget,
        budget_seconds=budget_seconds,
    )


def build_jsonl_records(
    durations: Mapping[str, float],
    failed: AbstractSet[str],
    *,
    skipped: AbstractSet[str] = frozenset(),
    run_id: str,
    recorded_at: str,
) -> tuple[DurationRecord, ...]:
    """Build deterministic JSONL duration records for a completed test run."""
    return tuple(
        DurationRecord(
            run=run_id,
            at=recorded_at,
            test=test,
            seconds=round(took, 3),
            outcome="failed" if test in failed else ("skipped" if test in skipped else "passed"),
        )
        for test, took in sorted(durations.items())
    )


def format_jsonl_lines(records: Sequence[DurationRecord]) -> tuple[str, ...]:
    """Serialize duration records to JSONL lines without trailing newlines."""
    return tuple(
        json.dumps(
            {
                "run": record.run,
                "at": record.at,
                "test": record.test,
                "seconds": record.seconds,
                "outcome": record.outcome,
            }
        )
        for record in records
    )


def format_terminal_lines(report: DurationBudgetReport) -> tuple[tuple[str, bool], ...]:
    """Render `(line, is_error)` tuples for a pytest terminal summary."""
    lines: list[tuple[str, bool]] = [
        (f"{took:7.2f}s {test}", False) for test, took in report.slowest
    ]
    if report.budget_seconds is not None:
        budget_label = f"{report.budget_seconds:g}"
        lines.extend(
            (f"{test} took {took:.2f}s, over the {budget_label}s budget per test", True)
            for test, took in report.over_budget
        )
    return tuple(lines)


def _parse_jsonl_rows(lines: Sequence[str]) -> list[tuple[str, str, str, float]]:
    rows: list[tuple[str, str, str, float]] = []
    for raw in lines:
        stripped = raw.strip()
        if not stripped:
            continue
        item = cast(dict[str, object], json.loads(stripped))
        rows.append(
            (
                str(item["run"]),
                str(item["at"]),
                str(item["test"]),
                float(cast(float | int | str, item["seconds"])),
            )
        )
    return rows


def summarize_jsonl_stats(
    lines: Sequence[str],
    *,
    max_runs: int = DEFAULT_STATS_RUNS,
    limit: int = DEFAULT_STATS_SHOWN,
) -> tuple[int, tuple[TestDurationStat, ...]]:
    """Aggregate median, max, last, and count per test across the most recent runs."""
    rows = _parse_jsonl_rows(lines)
    run_latest: dict[str, str] = {}
    for run_id, at, _, _ in rows:
        if run_id not in run_latest or at > run_latest[run_id]:
            run_latest[run_id] = at
    recent_runs = {
        run_id
        for run_id, _ in sorted(
            run_latest.items(),
            key=lambda item: (item[1], item[0]),
            reverse=True,
        )[:max_runs]
    }
    by_test: dict[str, list[tuple[str, float]]] = {}
    for run_id, at, test, seconds in rows:
        if run_id in recent_runs:
            by_test.setdefault(test, []).append((at, seconds))
    stats = [
        TestDurationStat(
            test=test,
            median_seconds=float(statistics.median(sec for _, sec in samples)),
            max_seconds=max(sec for _, sec in samples),
            last_seconds=max(samples, key=lambda pair: pair[0])[1],
            runs=len(samples),
        )
        for test, samples in by_test.items()
    ]
    stats.sort(key=lambda item: (-item.median_seconds, item.test))
    return len(run_latest), tuple(stats[:limit])


def format_stats_table(
    total_runs: int,
    stats: Sequence[TestDurationStat],
    *,
    max_runs: int = DEFAULT_STATS_RUNS,
) -> str:
    """Format aggregated duration statistics as a plain-text table."""
    header = [
        f"slowest tests over the last {max_runs} runs ({total_runs} runs in the log)",
        "  median     max    last  runs  test",
    ]
    body = [
        f"{item.median_seconds:7.2f}s{item.max_seconds:7.2f}s"
        f"{item.last_seconds:7.2f}s{item.runs:6d}  {item.test}"
        for item in stats
    ]
    return "\n".join((*header, *body))
