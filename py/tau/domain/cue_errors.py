"""Semiotic formatter for verbose CUE `cue vet` / `cue export` error walls (#680)."""

from __future__ import annotations

import re

_DISJUNCTION_RE = re.compile(r"\b\d+\s+errors in empty disjunction:")
_LOCATION_RE = re.compile(r"^\s*(\.?/?[A-Za-z0-9_./-]+\.cue:\d+:\d+)\s*$")
_CONFLICT_RE = re.compile(r"^([A-Za-z0-9_.\[\]\"-]+):\s*(.+)$")


def _append_unique(items: list[str], value: str) -> None:
    if value not in items:
        items.append(value)


def _extract_disjunction_branches(lines: list[str]) -> tuple[list[str], list[str], int]:
    """Separate top-level conflict lines, schema locations, and disjunction branch count."""
    conflicts: list[str] = []
    locations: list[str] = []
    branch_count = 0
    in_disjunction = False
    for raw in lines:
        line = raw.rstrip()
        if not line:
            continue
        loc_match = _LOCATION_RE.match(line)
        if loc_match:
            _append_unique(locations, loc_match.group(1))
        elif _DISJUNCTION_RE.search(line):
            _append_unique(conflicts, line)
            in_disjunction = True
        elif in_disjunction and line.startswith(("    ", "\t")):
            branch_count += 1
        else:
            in_disjunction = False
            if _CONFLICT_RE.match(line):
                _append_unique(conflicts, line)
    return conflicts, locations, branch_count


def format_cue_error(raw_stderr: str, *, max_lines: int = 8) -> str:
    """Compress verbose CUE stderr into a crisp 3-part semiotic diagnostic.

    Parts:
      1. What failed (field path & conflicting value)
      2. Governing schema/rule location
      3. Actionable fix hint (summarizing omitted disjunction branches)
    """
    stripped = raw_stderr.strip()
    if not stripped:
        return "CUE validation failed with empty stderr."

    lines = stripped.splitlines()
    conflicts, locations, branch_count = _extract_disjunction_branches(lines)

    what_failed = conflicts[0] if conflicts else lines[0].strip()
    schema_loc = locations[0] if locations else "schemas/"

    out: list[str] = [f"Failed: {what_failed}"]
    if len(conflicts) > 1:
        extra_budget = max(0, max_lines - 4)
        for extra in conflicts[1 : 1 + extra_budget]:
            out.append(f"  also: {extra}")
    out.append(f"Rule:   {schema_loc}")

    if branch_count > 0:
        out.append(
            f"Hint:   (+{branch_count} more allowed values; run `cue def ./schemas` to list)"
        )
    else:
        out.append("Hint:   run `cue vet -c ./schemas` and inspect the governing rule above")

    return "\n".join(out[: max(3, max_lines)])
