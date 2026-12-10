"""The git conformance suite (TEP-0004), run against the git CLI driver and `FakeGit`."""

from collections.abc import Sequence
from pathlib import Path

import pytest

from tau.adapters.git.cli import CliGit
from tau.adapters.process.subprocess import SubprocessProcess
from tau.contracts.git import Commit, Git, GitError
from tau.testing.conformance.git import GitConformance
from tau.testing.fakes.git import Committed, FakeGit


def _git(env: dict[str, str], at: Path, *args: str) -> str:
    return SubprocessProcess(lambda: env).run(["git", *args], cwd=at).checked().out


def _repo(
    root: Path,
    env: dict[str, str],
    history: Sequence[Committed],
    unfetched: frozenset[str] = frozenset(),
) -> CliGit:
    """`root`, a clone of an `origin` beside it that holds `history`, short of `unfetched`."""
    origin = root.with_name(f"{root.name}-origin")
    for at in (origin, root):
        at.mkdir()
        _git(env, at, "init", "-q", "-b", "main")
    for commit in history:
        if commit.on is not None:
            _git(env, origin, "checkout", "-q", "--detach", commit.on)
        for path, text in commit.writes.items():
            (origin / path).parent.mkdir(parents=True, exist_ok=True)
            (origin / path).write_text(text, encoding="utf-8")
            _git(env, origin, "add", path)
        body = ["-m", commit.body] if commit.body else []
        _git(env, origin, "commit", "-q", "-m", commit.subject, *body)
        for tag in commit.tags:
            _git(env, origin, "tag", tag)
    _git(env, root, "remote", "add", "origin", str(origin))
    if history:
        tags = [tag for c in history for tag in c.tags if tag not in unfetched]
        _git(
            env,
            root,
            "fetch",
            "-q",
            "origin",
            "HEAD",
            *(f"refs/tags/{t}:refs/tags/{t}" for t in tags),
        )
        _git(env, root, "checkout", "-q", "--detach", "FETCH_HEAD")
    return CliGit(SubprocessProcess(lambda: env), root)


class TestCliGit(GitConformance):
    @pytest.fixture(autouse=True)
    def _site(self, tmp_path: Path, git_env: dict[str, str]) -> None:
        self.root = tmp_path / "repo"
        self.env = git_env

    def open(self, history: Sequence[Committed], unfetched: frozenset[str] = frozenset()) -> Git:
        return _repo(self.root, self.env, history, unfetched)

    def commit_id(self, tag: str) -> str:
        origin = self.root.with_name(f"{self.root.name}-origin")
        return _git(self.env, origin, "rev-parse", f"{tag}^{{commit}}").strip()


class TestFakeGit(GitConformance):
    def open(self, history: Sequence[Committed], unfetched: frozenset[str] = frozenset()) -> Git:
        self.history = tuple(history)
        return FakeGit(self.history, unfetched)

    def commit_id(self, tag: str) -> str:
        return f"{next(i for i, c in enumerate(self.history) if tag in c.tags):040x}"


def test_a_path_is_from_the_top_even_when_git_runs_in_a_subdirectory(
    tmp_path: Path, git_env: dict[str, str]
) -> None:
    history = [
        Committed("py", files={"py/tau/a.py": "a"}),
        Committed("docs", files={"docs/a.md": "a"}),
    ]
    _repo(tmp_path / "repo", git_env, history)
    git = CliGit(SubprocessProcess(lambda: git_env), tmp_path / "repo" / "py")
    assert git.log("py/tau", since=None) == (Commit("py", ""),)
    assert [c.subject for c in git.log(".", since=None)] == ["docs", "py"]


def test_a_refusal_whose_message_is_not_utf8_is_still_a_git_error(
    tmp_path: Path, git_env: dict[str, str]
) -> None:
    git = _repo(tmp_path / "repo", git_env, [Committed("one")])
    with pytest.raises(GitError):
        git.merge_base("\udcff", "HEAD")
