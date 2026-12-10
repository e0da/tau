"""The git port's conformance suite (TEP-0004): every driver and `FakeGit` must pass it.

Subclass `GitConformance` as `Test<Driver>Git` with:

- `open(history, unfetched=...)`: a git port on a repository holding `history`, oldest first, with
  HEAD at its last commit (see `Committed`). The commits tagged in `unfetched` are held only by
  its `origin`; none of them is an ancestor of HEAD or of another commit.
- `commit_id(tag)`: the id of the commit `tag` names in the repository last opened.
"""

from __future__ import annotations

from collections.abc import Sequence

from tau.contracts.git import Commit, Git, GitError
from tau.testing.fakes.git import Committed

RESTACK = (
    Committed("base"),
    Committed("lower", files={"lower.txt": "lower\n"}, tags=("lower",)),
    Committed("upper", files={"upper.txt": "upper\n"}, tags=("reviewed",)),
    Committed(
        "lower, amended", files={"lower.txt": "lower, amended\n"}, on="lower", tags=("moved",)
    ),
    Committed("upper", files={"upper.txt": "upper\n"}, tags=("restacked",)),
    Committed(
        "upper, edited", files={"upper.txt": "upper, edited\n"}, on="moved", tags=("edited",)
    ),
    Committed(
        "indented", files={"code.py": "if x:\n    a()\n    b()\n"}, on="moved", tags=("indented",)
    ),
    Committed(
        "dedented", files={"code.py": "if x:\n    a()\nb()\n"}, on="moved", tags=("dedented",)
    ),
)


class GitConformance:
    def open(self, history: Sequence[Committed], unfetched: frozenset[str] = frozenset()) -> Git:
        raise NotImplementedError

    def commit_id(self, tag: str) -> str:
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
                Committed("py", files={"py/tau/a.py": "a"}),
                Committed("docs", files={"docs/a.md": "a"}),
                Committed("near", files={"py/tau_dev/a.py": "a"}),
                Committed("both", files={"py/tau/b.py": "b", "docs/b.md": "b"}),
            ]
        )
        assert [c.subject for c in git.log("py/tau", since=None)] == ["both", "py"]

    def test_log_since_a_tag_on_a_path_applies_both(self) -> None:
        git = self.open(
            [
                Committed("py", files={"py/tau/a.py": "a"}),
                Committed("docs", files={"docs/a.md": "a"}, tags=("v1",)),
                Committed("py again", files={"py/tau/a.py": "b"}),
                Committed("docs again", files={"docs/a.md": "b"}),
            ]
        )
        assert git.log("py/tau", since="v1") == (Commit("py again", ""),)

    def test_a_path_may_end_in_a_slash(self) -> None:
        git = self.open([Committed("py", files={"py/tau/a.py": "a"}), Committed("docs")])
        assert git.log("py/tau/", since=None) == (Commit("py", ""),)

    def test_a_body_has_no_trailing_newlines(self) -> None:
        git = self.open([Committed("one", body="why\n\n")])
        assert git.log(".", since=None) == (Commit("one", "why"),)

    def test_a_change_replayed_onto_a_moved_base_keeps_its_patch_id(self) -> None:
        git = self.open(RESTACK)
        reviewed = git.patch_id("reviewed~1", "reviewed")
        assert reviewed
        assert git.patch_id("moved", "restacked") == reviewed

    def test_a_different_change_has_a_different_patch_id(self) -> None:
        git = self.open(RESTACK)
        assert git.patch_id("moved", "edited") != git.patch_id("reviewed~1", "reviewed")

    def test_whitespace_is_part_of_the_change(self) -> None:
        git = self.open(RESTACK)
        assert git.patch_id("moved", "indented") != git.patch_id("moved", "dedented")

    def test_no_change_has_an_empty_patch_id(self) -> None:
        assert self.open(RESTACK).patch_id("restacked", "restacked") == ""

    def test_the_merge_base_is_the_common_ancestors_commit_id(self) -> None:
        git = self.open(RESTACK)
        assert git.merge_base("reviewed", "restacked") == git.merge_base("lower", "lower")
        assert git.patch_id(git.merge_base("reviewed", "edited"), "lower") == ""

    def test_has_commit_knows_tags_parents_and_head_and_nothing_else(self) -> None:
        git = self.open(RESTACK)
        assert git.has_commit("reviewed") and git.has_commit("reviewed~2")
        assert git.has_commit("HEAD")
        assert not git.has_commit("reviewed~3")
        assert not git.has_commit("f" * 40)

    def test_fetching_a_commit_origin_lacks_raises(self) -> None:
        git = self.open(RESTACK)
        try:
            git.fetch("f" * 40)
        except GitError:
            return
        raise AssertionError("fetched a commit nobody has")

    def test_fetch_brings_a_commit_only_origin_holds(self) -> None:
        history = [
            Committed("base", tags=("base",)),
            Committed("side", files={"side.txt": "side\n"}, tags=("side",)),
            Committed("main", on="base"),
        ]
        git = self.open(history, unfetched=frozenset({"side"}))
        side = self.commit_id("side")
        assert not git.has_commit(side)
        assert not git.has_commit(f"{side}~1")
        assert git.tags("*") == ("base",)
        git.fetch(side)
        assert git.has_commit(side)
        assert git.patch_id(f"{side}~1", side) == git.patch_id("base", side) != ""
        assert git.tags("*") == ("base",)
        assert not git.has_commit("side")

    def test_log_follows_heads_own_line_of_history(self) -> None:
        git = self.open(
            [Committed("base", tags=("base",)), Committed("side"), Committed("main", on="base")]
        )
        assert [c.subject for c in git.log(".", since=None)] == ["main", "base"]

    def test_log_on_a_file_path(self) -> None:
        git = self.open([Committed("a", files={"a.txt": "a"}), Committed("b")])
        assert [c.subject for c in git.log("a.txt", since=None)] == ["a"]

    def test_an_empty_repository_has_no_head(self) -> None:
        git = self.open([])
        assert not git.has_commit("HEAD")
        try:
            git.log(".", since=None)
        except GitError:
            return
        raise AssertionError("an empty repository has a log")
