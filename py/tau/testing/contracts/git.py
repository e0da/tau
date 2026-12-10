"""The git port's contract (TEP-0004): every driver and `FakeGit` pass the same checks.

Subclass `GitContract` as `Test<Driver>Git` with `open(history)`: a git port on a repository
whose one line of history is `history`, oldest first, with HEAD at its last commit.
"""

from __future__ import annotations

from collections.abc import Sequence

from tau.contracts.git import Commit, Git
from tau.testing.fakes.git import Committed


class GitContract:
    def open(self, history: Sequence[Committed]) -> Git:
        raise NotImplementedError

    def test_tags_are_those_matching_the_pattern_in_name_order(self) -> None:
        git = self.open(
            [
                Committed("one", tags=("tau/v0.2.0", "other/v9.0.0")),
                Committed("two", tags=("tau/v0.10.0",)),
            ]
        )
        assert git.tags("tau/v*") == ("tau/v0.10.0", "tau/v0.2.0")
        assert git.tags("none/*") == ()

    def test_log_is_every_commit_newest_first_with_its_body(self) -> None:
        git = self.open(
            [Committed("feat: one", body="why\n\nBREAKING CHANGE: all of it"), Committed("two")]
        )
        assert git.log(".", since=None) == (
            Commit("two", ""),
            Commit("feat: one", "why\n\nBREAKING CHANGE: all of it"),
        )

    def test_log_since_a_tag_leaves_out_the_tagged_commit_and_older(self) -> None:
        git = self.open([Committed("one"), Committed("two", tags=("v1",)), Committed("three")])
        assert git.log(".", since="v1") == (Commit("three", ""),)

    def test_log_keeps_only_commits_that_change_the_path(self) -> None:
        git = self.open(
            [
                Committed("py", paths=("py/tau/a.py",)),
                Committed("docs", paths=("docs/a.md",)),
                Committed("near", paths=("py/tau_lint/a.py",)),
                Committed("both", paths=("py/tau/b.py", "docs/b.md")),
            ]
        )
        assert [c.subject for c in git.log("py/tau", since=None)] == ["both", "py"]
