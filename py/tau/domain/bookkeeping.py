"""A pull request's bookkeeping comment: one comment, edited in place, holding a section per
machine summary (architecture counts, coverage, mutation, stack). Each section is fenced by
hidden markers, so one writer replaces its own section and leaves the rest alone."""

from __future__ import annotations

import re
from collections.abc import Sequence

from tau.domain.pr_state import Check

MARKER = "<!-- tau:bookkeeping -->"
TITLE = "### Bookkeeping\n\n_Machine-written by CI; edited in place. Write intent in the PR body._"


def _fence(name: str) -> tuple[str, str]:
    return f"<!-- tau:section {name} -->", f"<!-- /tau:section {name} -->"


def is_bookkeeping(body: str) -> bool:
    return body.startswith(MARKER)


def with_section(body: str | None, name: str, text: str) -> str:
    """The bookkeeping comment with section `name` set to `text`: replaced where it was, or added
    at the end, sections sorted by name. A new comment when `body` is None."""
    if not re.fullmatch(r"[a-z][a-z0-9_-]*", name):
        raise ValueError(f"section name {name!r} must be a lowercase identifier")
    if MARKER in text or re.search(r"<!-- /?tau:section\b", text):
        raise ValueError(f"section {name} text holds a bookkeeping marker")
    pattern = r"<!-- tau:section ([a-z][a-z0-9_-]*) -->\n.*?\n<!-- /tau:section \1 -->"
    found = {m.group(1): m.group(0) for m in re.finditer(pattern, body or "", re.S)}
    start, end = _fence(name)
    found[name] = f"{start}\n{text.strip()}\n{end}"
    return "\n\n".join([MARKER, TITLE, *(found[n] for n in sorted(found))]) + "\n"


def stack_section(number: int, stack: Sequence[int]) -> str:
    """The Stack section: this PR's place in its stack, bottom first."""
    if len(stack) == 1:
        return "### Stack\n\nNot stacked."
    chain = " → ".join(f"**#{n}** (this PR)" if n == number else f"#{n}" for n in stack)
    return f"### Stack\n\nBottom first: {chain}"


def checks_section(checks: Sequence[Check]) -> str:
    """The Checks section: the latest run of each check at the head, failures first."""
    if not checks:
        return "### Checks\n\nNo checks reported on this head."
    order = {"fail": 0, "pending": 1, "pass": 2, "skipped": 3}
    counts = {s: sum(c.state == s for c in checks) for s in order}
    summary = ", ".join(f"{n} {s}" for s, n in counts.items() if n)
    rows = [
        f"| {f'[{c.name}]({c.link})' if c.link else c.name} | {c.state} |"
        for c in sorted(checks, key=lambda c: (order[c.state], c.name))
    ]
    return "\n".join(["### Checks", "", summary, "", "| Check | Result |", "| --- | --- |", *rows])
