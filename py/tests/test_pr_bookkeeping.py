from __future__ import annotations

import pytest

from tau.app.pr.bookkeeping import update
from tau.contracts.pr import Comment
from tau.domain.bookkeeping import MARKER, with_section


class Thread:
    def __init__(self, comments: list[Comment]) -> None:
        self.store = {c.id: c.body for c in comments}

    def comments(self, pr_number: int) -> list[Comment]:
        return [Comment(i, b) for i, b in self.store.items()]

    def add_comment(self, pr_number: int, body: str) -> None:
        self.store[max(self.store, default=0) + 1] = body

    def edit_comment(self, comment_id: int, body: str) -> None:
        self.store[comment_id] = body


def test_the_first_section_creates_one_marked_comment() -> None:
    forge = Thread([Comment(1, "a review")])
    update(7, "architecture", "| breaks | 53 |", thread=forge)
    assert len(forge.store) == 2
    assert forge.store[2].startswith(MARKER)
    assert "| breaks | 53 |" in forge.store[2]


def test_a_section_is_replaced_in_place_and_others_kept() -> None:
    forge = Thread([])
    update(7, "architecture", "old", thread=forge)
    update(7, "coverage", "91%", thread=forge)
    update(7, "architecture", "new", thread=forge)
    assert len(forge.store) == 1
    body = forge.store[1]
    assert "new" in body and "old" not in body and "91%" in body
    assert body.index("tau:section architecture") < body.index("tau:section coverage")


def test_a_section_name_must_be_an_identifier() -> None:
    with pytest.raises(ValueError, match="lowercase identifier"):
        with_section(None, "Bad Name", "x")
