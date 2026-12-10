"""The pre-push gate judges only what a push introduces: the commits no remote ref has yet."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tau.app.gate import check_gate_for_push

ZERO = "0" * 40


class Repo:
    """A working clone with a bare origin, confined under tmp_path."""

    def __init__(self, tmp_path: Path, env: dict[str, str]) -> None:
        self.env = {**env, "GIT_CEILING_DIRECTORIES": str(tmp_path)}
        self.origin = tmp_path / "origin.git"
        self.root = tmp_path / "work"
        self.root.mkdir()
        self.git_at(tmp_path, "init", "--bare", "-b", "main", str(self.origin))
        self.git("init", "-b", "main")
        self.git("remote", "add", "origin", str(self.origin))
        assert self.git("rev-parse", "--show-toplevel") == str(self.root.resolve())

    def git_at(self, cwd: Path, *args: str) -> str:
        proc = subprocess.run(
            ["git", "-C", str(cwd), "-c", "user.email=t@example.com", "-c", "user.name=T", *args],
            capture_output=True,
            text=True,
            check=True,
            env=self.env,
        )
        return proc.stdout.strip()

    def git(self, *args: str) -> str:
        return self.git_at(self.root, *args)

    def commit(self, message: str, files: dict[str, str]) -> str:
        for rel, text in files.items():
            path = self.root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        self.git("add", ".")
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "HEAD")

    def push(self, branch: str) -> None:
        self.git("push", "-q", "--force", "origin", f"{branch}:{branch}")

    def check(self, branch: str, local: str, remote: str, gate_dir: Path) -> bool:
        ref = f"refs/heads/{branch}"
        allowed, _ = check_gate_for_push(
            self.root, gate_dir=gate_dir, stdin_text=f"{ref} {local} {ref} {remote}\n"
        )
        return allowed


CALC = "def add(a: int, b: int) -> int:\n    return a + b\n"
TEST = "from tau.domain.calc import add\n\n\ndef test_add() -> None:\n    assert add(2, 3) == 5\n"


@pytest.fixture
def stacked(tmp_path: Path, git_env: dict[str, str]) -> Repo:
    """main, a parent branch and a docs child, all pushed; then main moves and both rebase."""
    repo = Repo(tmp_path, git_env)
    repo.commit(
        "base",
        {
            "py/tau/__init__.py": "",
            "py/tau/domain/__init__.py": "",
            "py/tau/domain/calc.py": CALC,
            "py/tests/test_calc.py": TEST,
        },
    )
    repo.push("main")
    repo.git("switch", "-q", "-c", "parent")
    repo.commit("parent docs", {"docs/parent.md": "parent\n"})
    repo.push("parent")
    repo.git("switch", "-q", "-c", "child")
    repo.commit("child docs", {"docs/child.md": "child\n"})
    repo.push("child")
    repo.git("switch", "-q", "main")
    repo.commit(
        "main moves",
        {"py/tau/domain/calc.py": CALC + "\n\ndef neg(a: int) -> int:\n    return -a\n"},
    )
    repo.push("main")
    repo.git("rebase", "-q", "main", "parent")
    repo.push("parent")
    repo.git("rebase", "-q", "--onto", "parent", "origin/child~1", "child")
    return repo


def test_rebased_docs_only_child_needs_no_verdict(stacked: Repo, tmp_path: Path) -> None:
    """(a) The child's push introduces only docs; main's domain change was pushed beneath it."""
    remote = stacked.git("rev-parse", "origin/child")
    local = stacked.git("rev-parse", "child")
    assert stacked.check("child", local, remote, tmp_path / "gate") is True


def test_child_changing_a_domain_module_needs_a_verdict(stacked: Repo, tmp_path: Path) -> None:
    """(b) A domain change in the child's own commit is still gated."""
    remote = stacked.git("rev-parse", "origin/child")
    local = stacked.commit("child code", {"py/tau/domain/calc.py": CALC + "\n\nX = 1\n"})
    assert stacked.check("child", local, remote, tmp_path / "gate") is False


def test_child_weakening_a_test_needs_a_verdict(stacked: Repo, tmp_path: Path) -> None:
    """(c) Dropping an assert can let a mutant survive, so a test-only change is gated."""
    remote = stacked.git("rev-parse", "origin/child")
    weakened = TEST.replace("assert add(2, 3) == 5", "add(2, 3)")
    local = stacked.commit("weaken test", {"py/tests/test_calc.py": weakened})
    assert stacked.check("child", local, remote, tmp_path / "gate") is False


def test_new_branch_with_nothing_new_needs_no_verdict(stacked: Repo, tmp_path: Path) -> None:
    """A new remote branch at a commit the remote already has introduces nothing."""
    local = stacked.git("rev-parse", "origin/parent")
    assert stacked.check("copy", local, ZERO, tmp_path / "gate") is True


def test_new_merge_commit_judges_the_whole_tree(stacked: Repo, tmp_path: Path) -> None:
    """A merge among the new commits has no single base, so the push needs a verdict."""
    remote = stacked.git("rev-parse", "origin/child")
    stacked.git("switch", "-q", "-c", "side", "parent")
    stacked.commit("side docs", {"docs/side.md": "side\n"})
    stacked.git("switch", "-q", "child")
    stacked.git("merge", "-q", "--no-ff", "-m", "merge side", "side")
    local = stacked.git("rev-parse", "HEAD")
    assert stacked.check("child", local, remote, tmp_path / "gate") is False
