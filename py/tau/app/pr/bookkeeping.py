"""`pr.bookkeeping.update`: set one section of a PR's bookkeeping comment, creating it once."""

from __future__ import annotations

from tau.contracts.pr import Thread
from tau.domain.bookkeeping import is_bookkeeping, with_section


def update(pr_number: int, section: str, text: str, *, thread: Thread) -> None:
    """Replace `section` of the PR's bookkeeping comment with `text`, leaving the other sections
    as they are. The comment is created the first time and edited in place after that."""
    found = next((c for c in thread.comments(pr_number) if is_bookkeeping(c.body)), None)
    if found is None:
        thread.add_comment(pr_number, with_section(None, section, text))
    else:
        thread.edit_comment(found.id, with_section(found.body, section, text))
