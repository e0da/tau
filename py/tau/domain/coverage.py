"""Pure changed-line coverage analysis from unified diffs and coverage.py JSON."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import cast

_HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


@dataclass(frozen=True, slots=True)
class FileCoverage:
    """Changed-line coverage for one measured file."""

    path: str
    covered: int
    total: int
    uncovered: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class CoverageReport:
    """Changed-line coverage across a PR, plus optional total coverage against base."""

    files: tuple[FileCoverage, ...]
    head_percent: float | None = None
    base_percent: float | None = None


def changed_lines(diff: str) -> dict[str, frozenset[int]]:
    """Map each path in a unified diff (`git diff -U0`) to its added/changed new-file lines."""
    per_file: dict[str, set[int]] = {}
    current: str | None = None
    for line in diff.splitlines():
        if line.startswith("+++ "):
            target = line[4:].strip()
            current = None if target == "/dev/null" else target.removeprefix("b/")
        elif current is not None and (m := _HUNK_RE.match(line)):
            start = int(m.group(1))
            count = 1 if m.group(2) is None else int(m.group(2))
            if count > 0:
                per_file.setdefault(current, set()).update(range(start, start + count))
    return {path: frozenset(lines) for path, lines in sorted(per_file.items()) if lines}


def _int_set(value: object) -> frozenset[int]:
    if not isinstance(value, list):
        return frozenset()
    return frozenset(x for x in cast(list[object], value) if isinstance(x, int))


def _percent(data: Mapping[str, object] | None) -> float | None:
    if not isinstance(data, Mapping):
        return None
    totals = data.get("totals")
    if not isinstance(totals, Mapping):
        return None
    raw = cast(Mapping[str, object], totals).get("percent_covered")
    return float(raw) if isinstance(raw, int | float) and not isinstance(raw, bool) else None


def _lookup(files: Mapping[str, object], path: str) -> Mapping[str, object] | None:
    entry = files.get(path)
    if entry is None:
        entry = files.get(path.removeprefix("py/"))
    return cast(Mapping[str, object], entry) if isinstance(entry, Mapping) else None


def coverage_on_changed(
    coverage: Mapping[str, object],
    changed: Mapping[str, frozenset[int]],
    *,
    base: Mapping[str, object] | None = None,
) -> CoverageReport:
    """Compute covered/total and uncovered lines for each changed file present in `coverage`."""
    raw_files = coverage.get("files")
    files_map: Mapping[str, object] = (
        cast(Mapping[str, object], raw_files) if isinstance(raw_files, Mapping) else {}
    )
    results: list[FileCoverage] = []
    for path, lines in sorted(changed.items()):
        entry = _lookup(files_map, path)
        if entry is None:
            continue
        executed = _int_set(entry.get("executed_lines"))
        missing = _int_set(entry.get("missing_lines"))
        covered = len(lines & executed)
        uncovered = tuple(sorted(lines & missing))
        total = covered + len(uncovered)
        if total > 0:
            results.append(FileCoverage(path, covered, total, uncovered))
    results.sort(key=lambda f: (not f.uncovered, f.path))
    return CoverageReport(tuple(results), _percent(coverage), _percent(base))
