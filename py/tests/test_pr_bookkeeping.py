from __future__ import annotations

import json
import subprocess

import pytest

from tau.adapters.gh_pr import SubprocessGh
from tau.app.pr.bookkeeping import update
from tau.contracts.pr import Comment, PRRef
from tau.domain.bookkeeping import MARKER, stack_section, with_section


class Pulls:
    def __init__(self, prs: list[PRRef]) -> None:
        self.prs = prs

    def open_prs(self) -> list[PRRef]:
        return self.prs

    def view_pr(self, pr_number: int) -> dict[str, object]:
        return {}


ALONE = Pulls([PRRef(7, "main", "b7")])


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
    update(7, {"architecture": "| breaks | 53 |"}, pulls=ALONE, thread=forge)
    assert len(forge.store) == 2
    assert forge.store[2].startswith(MARKER)
    assert "| breaks | 53 |" in forge.store[2]


def test_a_section_is_replaced_in_place_and_others_kept() -> None:
    forge = Thread([])
    update(7, {"architecture": "old"}, pulls=ALONE, thread=forge)
    update(7, {"coverage": "91%"}, pulls=ALONE, thread=forge)
    update(7, {"architecture": "new"}, pulls=ALONE, thread=forge)
    assert len(forge.store) == 1
    body = forge.store[1]
    assert "new" in body and "old" not in body and "91%" in body
    assert body.index("tau:section architecture") < body.index("tau:section coverage")


def test_a_section_name_must_be_an_identifier() -> None:
    with pytest.raises(ValueError, match="lowercase identifier"):
        with_section(None, "Bad Name", "x")


@pytest.mark.parametrize(
    "text", ["a\n<!-- /tau:section x -->\nb", f"{MARKER}\nb", "<!-- tau:section y -->"]
)
def test_section_text_holding_a_marker_is_refused(text: str) -> None:
    with pytest.raises(ValueError, match="holds a bookkeeping marker"):
        with_section(None, "x", text)


def test_the_gh_driver_reads_comments_across_pretty_printed_pages() -> None:
    pages = [[{"id": 1, "body": "a"}], [{"id": 2, "body": "b\nc"}]]

    def run(argv: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        assert "--slurp" in argv
        return subprocess.CompletedProcess(argv, 0, json.dumps(pages, indent=2), "")

    assert [(c.id, c.body) for c in SubprocessGh(run).comments(7)] == [(1, "a"), (2, "b\nc")]


def test_the_stack_section_is_read_from_branches() -> None:
    prs = [PRRef(5, "main", "a"), PRRef(7, "a", "b"), PRRef(9, "b", "c"), PRRef(3, "main", "z")]
    forge = Thread([])
    update(7, {}, pulls=Pulls(prs), thread=forge)
    assert "Bottom first: #5 → **#7** (this PR) → #9" in forge.store[1]


def test_a_pr_on_main_alone_is_not_stacked() -> None:
    assert stack_section(7, [7]).endswith("Not stacked.")


@pytest.mark.parametrize(
    "section", ["architecture", "architecture=", "=f", "architecture=/no/such"]
)
def test_a_malformed_section_is_refused_cleanly(
    section: str, capsys: pytest.CaptureFixture[str]
) -> None:
    from tau.entrypoints.cli import main

    with pytest.raises(SystemExit) as exit_:
        main(["pr", "bookkeeping", "update", "7", "--section", section])
    assert exit_.value.code == 2
    assert "must be NAME=FILE" in capsys.readouterr().err
