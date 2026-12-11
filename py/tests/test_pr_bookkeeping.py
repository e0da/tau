from __future__ import annotations

import json
import subprocess

import pytest

from tau.adapters.gh_pr import SubprocessGh
from tau.app.pr.bookkeeping import update
from tau.contracts.pr import Comment, PRRef
from tau.domain.bookkeeping import (
    MARKER,
    checks_section,
    records_section,
    stack_section,
    with_section,
)
from tau.domain.pr_state import Check, Record


class Pulls:
    def __init__(self, prs: list[PRRef]) -> None:
        self.prs = prs
        self.rollup: list[dict[str, object]] = []
        self.files: list[dict[str, object]] = []

    def open_prs(self) -> list[PRRef]:
        return self.prs

    def view_pr(self, pr_number: int) -> dict[str, object]:
        return {"statusCheckRollup": self.rollup, "files": self.files}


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


def test_the_checks_section_lists_failures_first_with_links() -> None:
    text = checks_section(
        [Check("b", "pass", "u"), Check("a", "fail", ""), Check("c", "pending", "")]
    )
    assert "1 fail, 1 pending, 1 pass" in text
    assert (
        text.index("| a | fail |") < text.index("| c | pending |") < text.index("| [b](u) | pass |")
    )


def test_no_checks_says_so() -> None:
    assert checks_section([]).endswith("No checks reported on this head.")


def test_update_writes_the_checks_section_from_the_forge() -> None:
    pulls = Pulls([PRRef(7, "main", "b7")])
    pulls.rollup = [{"name": "ci", "status": "COMPLETED", "conclusion": "FAILURE"}]
    forge = Thread([])
    update(7, {}, pulls=pulls, thread=forge)
    assert "| ci | fail |" in forge.store[1]


def test_sections_follow_canonical_order_with_unknowns_alphabetical_after() -> None:
    body: str | None = None
    for name in (
        "zeta",
        "review",
        "records",
        "alpha",
        "coverage",
        "mutation",
        "architecture",
        "checks",
        "stack",
    ):
        body = with_section(body, name, name)
    assert body is not None
    positions = [
        body.index(f"tau:section {name}")
        for name in (
            "stack",
            "checks",
            "architecture",
            "mutation",
            "coverage",
            "records",
            "review",
            "alpha",
            "zeta",
        )
    ]
    assert positions == sorted(positions)


def test_records_section_lists_ids_and_flags_provisional_first() -> None:
    text = records_section(
        [
            Record("tep-0347", "docs/teps/0347-pr-state.md", "modified", False),
            Record("r-new-collisions", "docs/records/r-new-collisions.md", "added", True),
        ]
    )
    assert "### Records" in text
    assert "`r-new-collisions`" in text
    assert "needs number before review" in text
    assert "`tep-0347`" in text
    assert text.index("r-new-collisions") < text.index("tep-0347")


def test_no_records_says_so() -> None:
    assert records_section([]).endswith("No records changed.")


def test_update_writes_the_records_section_from_the_forge_in_order() -> None:
    pulls = Pulls([PRRef(7, "main", "b7")])
    pulls.files = [{"path": "docs/teps/0347-pr-state.md", "changeType": "ADDED"}]
    forge = Thread([])
    update(7, {"architecture": "arch"}, pulls=pulls, thread=forge)
    body = forge.store[1]
    assert "`tep-0347`" in body
    assert (
        body.index("tau:section stack")
        < body.index("tau:section checks")
        < body.index("tau:section architecture")
        < body.index("tau:section records")
    )


def test_the_gh_driver_requests_changed_files_in_view_pr() -> None:
    seen: list[list[str]] = []

    def run(argv: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        seen.append(argv)
        if argv[:3] == ["gh", "pr", "view"]:
            return subprocess.CompletedProcess(
                argv, 0, json.dumps({"files": [{"path": "docs/teps/0010-grammar.md"}]}), ""
            )
        graphql: dict[str, object] = {
            "data": {
                "repository": {
                    "pullRequest": {
                        "reviewThreads": {"pageInfo": {"hasNextPage": False}, "nodes": []}
                    }
                }
            }
        }
        return subprocess.CompletedProcess(argv, 0, json.dumps(graphql), "")

    payload = SubprocessGh(run).view_pr(7)
    view_args = seen[0]
    fields = view_args[view_args.index("--json") + 1].split(",")
    assert "files" in fields
    assert payload["files"] == [{"path": "docs/teps/0010-grammar.md"}]
