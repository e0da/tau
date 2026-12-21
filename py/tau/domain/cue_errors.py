"""Semiotic formatter for verbose CUE `cue vet` / `cue export` error walls (#680)."""

from __future__ import annotations

import re

_DISJUNCTION_RE = re.compile(
    r"^(?:([A-Za-z0-9_.\[\]\"-]+):\s*)?(\d+)\s+errors in empty disjunction:"
)
_LOCATION_RE = re.compile(r"^\s*(\.?/?[A-Za-z0-9_./-]+\.cue:[\d,]+:\d+)\s*$")
_CONFLICT_RE = re.compile(r"^([A-Za-z0-9_.\[\]\"-]+):\s*(.+)$")


def _append_unique(items: list[str], value: str) -> None:
    if value not in items:
        items.append(value)


def _is_disjunction_branch(
    line: str,
    *,
    in_disjunction: bool,
    remaining_branches: int,
    disjunction_prefix: str | None,
) -> bool:
    if not in_disjunction:
        return False
    if line.startswith(("    ", "\t")):
        return True
    return (
        remaining_branches > 0
        and disjunction_prefix is not None
        and (line.startswith(f"{disjunction_prefix}:") or line.startswith(f"{disjunction_prefix}."))
    )


def _extract_disjunction_branches(lines: list[str]) -> tuple[list[str], list[str], int]:
    """Separate top-level conflict lines, schema locations, and disjunction branch count."""
    conflicts: list[str] = []
    locations: list[str] = []
    branch_count = 0
    in_disjunction = False
    disjunction_prefix: str | None = None
    remaining_branches = 0
    for raw in lines:
        line = raw.rstrip()
        if not line:
            continue
        if loc_match := _LOCATION_RE.match(line):
            _append_unique(locations, loc_match.group(1))
            continue
        if disj_match := _DISJUNCTION_RE.search(line):
            _append_unique(conflicts, line)
            in_disjunction = True
            disjunction_prefix = disj_match.group(1)
            remaining_branches = int(disj_match.group(2))
            continue
        if _is_disjunction_branch(
            line,
            in_disjunction=in_disjunction,
            remaining_branches=remaining_branches,
            disjunction_prefix=disjunction_prefix,
        ):
            branch_count += 1
            remaining_branches = max(0, remaining_branches - 1)
            if remaining_branches == 0 and not line.startswith(("    ", "\t")):
                in_disjunction = False
                disjunction_prefix = None
            continue
        in_disjunction = False
        disjunction_prefix = None
        remaining_branches = 0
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
        extra_budget = max(0, max_lines - 3)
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
