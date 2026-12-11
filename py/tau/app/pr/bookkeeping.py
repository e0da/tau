"""`pr.bookkeeping.update`: write a PR's bookkeeping comment, the one writer of every section."""

from __future__ import annotations

from collections.abc import Mapping

from tau.contracts.pr import Pulls, Thread
from tau.domain.bookkeeping import (
    checks_section,
    is_bookkeeping,
    records_section,
    stack_section,
    with_section,
)
from tau.domain.pr_state import checks, records, stack_of


def update(pr_number: int, given: Mapping[str, str], *, pulls: Pulls, thread: Thread) -> None:
    """Rebuild the PR's bookkeeping comment: the sections tau reads from the forge, plus the
    `given` sections other jobs measured, keeping any section not rebuilt this time. The comment
    is created the first time and edited in place after that."""
    pr = pulls.view_pr(pr_number)
    sections = {
        "stack": stack_section(pr_number, stack_of(pr_number, pulls.open_prs())),
        "checks": checks_section(checks(pr.get("statusCheckRollup"))),
        "records": records_section(records(pr.get("files"))),
        **given,
    }
    found = next((c for c in thread.comments(pr_number) if is_bookkeeping(c.body)), None)
    body = found.body if found else None
    for name, text in sorted(sections.items()):
        body = with_section(body, name, text)
    if found is None:
        thread.add_comment(pr_number, str(body))
    else:
        thread.edit_comment(found.id, str(body))
