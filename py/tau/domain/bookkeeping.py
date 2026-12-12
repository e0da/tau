"""A pull request's bookkeeping comment: one comment, edited in place, holding a section per
machine summary (architecture counts, coverage, mutation, stack). Each section is fenced by
hidden markers, so one writer replaces its own section and leaves the rest alone."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence

from tau.domain.coverage import CoverageReport
from tau.domain.mutation import MutationReport
from tau.domain.pr_state import AgentReview, Check, Record

MARKER = "<!-- tau:bookkeeping -->"
TITLE = "### Bookkeeping\n\n_Machine-written by CI; edited in place. Write intent in the PR body._"
_NO_CHANGE_PP = 0.05
_PCT = 100
_SHORT_SHA = 7
SECTION_ORDER: Mapping[str, int] = {
    "stack": 10,
    "checks": 20,
    "architecture": 30,
    "mutation": 40,
    "coverage": 50,
    "records": 60,
    "review": 70,
}


def _fence(name: str) -> tuple[str, str]:
    return f"<!-- tau:section {name} -->", f"<!-- /tau:section {name} -->"


def is_bookkeeping(body: str) -> bool:
    return body.startswith(MARKER)


def with_section(body: str | None, name: str, text: str) -> str:
    """The bookkeeping comment with section `name` set to `text`: replaced where it was, or added
    in canonical section order (unknown sections after, sorted by name)."""
    if not re.fullmatch(r"[a-z][a-z0-9_-]*", name):
        raise ValueError(f"section name {name!r} must be a lowercase identifier")
    if MARKER in text or re.search(r"<!-- /?tau:section\b", text):
        raise ValueError(f"section {name} text holds a bookkeeping marker")
    pattern = r"<!-- tau:section ([a-z][a-z0-9_-]*) -->\n.*?\n<!-- /tau:section \1 -->"
    found = {m.group(1): m.group(0) for m in re.finditer(pattern, body or "", re.S)}
    start, end = _fence(name)
    found[name] = f"{start}\n{text.strip()}\n{end}"
    ordered = sorted(found, key=lambda n: (n not in SECTION_ORDER, SECTION_ORDER.get(n, 0), n))
    return "\n\n".join([MARKER, TITLE, *(found[n] for n in ordered)]) + "\n"


def stack_section(number: int, stack: Sequence[int]) -> str:
    """The Stack section: this PR's place in its stack, bottom first."""
    if len(stack) == 1:
        return "### Stack\n\nNot stacked."
    chain = " → ".join(f"**#{n}** (this PR)" if n == number else f"#{n}" for n in stack)
    return f"### Stack\n\nBottom first: {chain}"


def _escape_check_name(name: str) -> str:
    return name.replace("|", r"\|").replace("[", r"\[").replace("]", r"\]")


def checks_section(checks: Sequence[Check]) -> str:
    """The Checks section: the latest run of each check at the head, failures first."""
    if not checks:
        return "### Checks\n\nNo checks reported on this head."
    order = {"fail": 0, "pending": 1, "pass": 2, "skipped": 3}
    counts = {s: sum(c.state == s for c in checks) for s in order}
    summary = ", ".join(f"{n} {s}" for s, n in counts.items() if n)
    rows = [
        f"| {f'[{_escape_check_name(c.name)}]({c.link})' if c.link else _escape_check_name(c.name)}"
        f" | {c.state} |"
        for c in sorted(checks, key=lambda c: (order[c.state], c.name))
    ]
    return "\n".join(["### Checks", "", summary, "", "| Check | Result |", "| --- | --- |", *rows])


def records_section(records: Sequence[Record]) -> str:
    """The Records section: TEPs, ADRs and planning records changed by the PR."""
    if not records:
        return "### Records\n\nNo records changed."
    rows = [
        (
            f"| `{r.id}`"
            f"{' (provisional: needs number before review)' if r.provisional else ''} "
            f"| {r.change} | `{r.path}` |"
        )
        for r in sorted(records, key=lambda r: (not r.provisional, r.id, r.path))
    ]
    return "\n".join(["### Records", "", "| Record | Change | Path |", "| --- | --- |", *rows])


def _line_ranges(lines: Sequence[int]) -> str:
    if not lines:
        return "—"
    ranges: list[str] = []
    start = prev = lines[0]
    for line in lines[1:]:
        if line == prev + 1:
            prev = line
        else:
            ranges.append(f"{start}-{prev}" if start != prev else str(start))
            start = prev = line
    ranges.append(f"{start}-{prev}" if start != prev else str(start))
    return ", ".join(ranges)


def _coverage_base_delta(head: float | None, base: float | None) -> str:
    if head is None:
        return "base not measured"
    if base is None:
        return f"Overall: {head:.1f}% (base not measured)"
    delta = head - base
    if abs(delta) < _NO_CHANGE_PP:
        return f"Overall: {head:.1f}% (base {base:.1f}%, no change)"
    return f"Overall: {head:.1f}% (base {base:.1f}%, {delta:+.1f} pp)"


def coverage_section(report: CoverageReport, *, run_url: str = "") -> str:
    """The Coverage section: covered/total on changed lines per file, plus uncovered lines."""
    parts: list[str] = []
    if report.files:
        covered = sum(f.covered for f in report.files)
        total = sum(f.total for f in report.files)
        parts.append(f"Changed lines: {covered}/{total} ({covered / total * _PCT:.1f}%)")
    else:
        parts.append("No executable lines changed")
    parts.append(_coverage_base_delta(report.head_percent, report.base_percent))
    if run_url:
        parts.append(f"[CI run]({run_url})")
    summary = " · ".join(parts)
    if not report.files:
        return f"### Coverage\n\n{summary}."
    rows = [
        f"| `{f.path}` | {f.covered}/{f.total} | {_line_ranges(f.uncovered)} |"
        for f in sorted(report.files, key=lambda f: (not f.uncovered, f.path))
    ]
    return "\n".join(
        [
            "### Coverage",
            "",
            summary,
            "",
            "| File | Covered | Uncovered lines |",
            "| --- | ---: | --- |",
            *rows,
        ]
    )


def _mutation_base_delta(report: MutationReport) -> str:
    if report.base_killed is None or report.base_total is None:
        return "base not measured"
    head_rate = (report.killed / report.total * _PCT) if report.total else float(_PCT)
    base_rate = (
        (report.base_killed / report.base_total * _PCT) if report.base_total else float(_PCT)
    )
    delta = head_rate - base_rate
    if abs(delta) < _NO_CHANGE_PP:
        return f"base {base_rate:.1f}%, no change"
    return f"base {base_rate:.1f}%, {delta:+.1f} pp"


def mutation_section(report: MutationReport, *, run_url: str = "") -> str:
    """The Mutation section: killed/total on changed domain modules, listing any survivors."""
    parts: list[str] = []
    if not report.modules:
        parts.append("No domain modules changed")
    elif report.total == 0:
        parts.append(f"0 mutants in {len(report.modules)} changed module(s)")
    else:
        pct = report.killed / report.total * _PCT
        parts.append(f"Killed: {report.killed}/{report.total} ({pct:.1f}%)")
    parts.append(_mutation_base_delta(report))
    if run_url:
        parts.append(f"[CI run]({run_url})")
    summary = " · ".join(parts)
    if not report.modules or report.total == 0:
        return f"### Mutation\n\n{summary}."
    if not report.survivors:
        return f"### Mutation\n\n{summary}.\n\nNo survivors."
    rows = [
        f"| `{s.module}` | {s.line} | {s.mutant} |"
        for s in sorted(report.survivors, key=lambda s: (s.module, s.line, s.mutant))
    ]
    return "\n".join(
        [
            "### Mutation",
            "",
            summary,
            "",
            "| Module | Line | Mutant |",
            "| --- | ---: | --- |",
            *rows,
        ]
    )


def review_section(review: AgentReview | None) -> str:
    """The Review section: latest agent review round, verdict, reviewed head, and drift."""
    if review is None:
        return "### Review\n\nNo agent review yet."
    if not review.reviewed_head:
        head_clause = "(head unknown)"
    elif review.head_moved:
        head_clause = (
            f"at `{review.reviewed_head[:_SHORT_SHA]}` "
            f"(head moved to `{review.current_head[:_SHORT_SHA]}`)"
        )
    else:
        head_clause = f"at `{review.reviewed_head[:_SHORT_SHA]}` (head unchanged)"
    return (
        f"### Review\n\nRound {review.round}: **{review.verdict}** "
        f"{head_clause} · reviewer: `{review.reviewer}`"
    )
