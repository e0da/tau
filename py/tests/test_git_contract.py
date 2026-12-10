"""The git contract suite (TEP-0004), run against the git CLI driver and `FakeGit`."""

from collections.abc import Sequence
from pathlib import Path

import pytest

from tau.adapters.git.cli import CliGit
from tau.adapters.process.subprocess import SubprocessProcess
from tau.contracts.git import Commit, Git
from tau.testing.contracts.git import GitContract
from tau.testing.fakes.git import Committed, FakeGit


def _repo(root: Path, env: dict[str, str], history: Sequence[Committed]) -> CliGit:
    process = SubprocessProcess(lambda: env)
    git = CliGit(process, root)

    def run(*args: str) -> None:
        process.run(["git", *args], cwd=root).checked()

    root.mkdir()
    run("init", "-q", "-b", "main")
    for commit in history:
        if commit.on is not None:
            run("checkout", "-q", "--detach", commit.on)
        for path, text in commit.writes.items():
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            (root / path).write_text(text, encoding="utf-8")
            run("add", path)
        run("commit", "-q", "-m", commit.subject, *(["-m", commit.body] if commit.body else []))
        for tag in commit.tags:
            run("tag", tag)
    return git


class TestCliGit(GitContract):
    @pytest.fixture(autouse=True)
    def _site(self, tmp_path: Path, git_env: dict[str, str]) -> None:
        self.root = tmp_path / "repo"
        self.env = git_env

    def open(self, history: Sequence[Committed]) -> Git:
        return _repo(self.root, self.env, history)


class TestFakeGit(GitContract):
    def open(self, history: Sequence[Committed]) -> Git:
        return FakeGit(tuple(history))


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
