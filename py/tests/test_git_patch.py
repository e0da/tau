"""A restack keeps a PR's patch; a real edit changes it (Gerrit's TRIVIAL_REBASE via patch-id)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tau.adapters.git_patch import SubprocessPatchIds

IDENTITY = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.com",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.com",
}


@pytest.fixture
def env(git_env: dict[str, str]) -> dict[str, str]:
    return {**git_env, **IDENTITY}


def _git(repo: Path, env: dict[str, str], *args: str) -> str:
    out = subprocess.run(["git", *args], cwd=repo, env=env, check=True, capture_output=True)
    return out.stdout.decode().strip()


def _commit(repo: Path, env: dict[str, str], name: str, text: str) -> str:
    (repo / name).write_text(text)
    _git(repo, env, "add", name)
    _git(repo, env, "commit", "-qm", name)
    return _git(repo, env, "rev-parse", "HEAD")


def test_a_restacked_identical_patch_is_the_same_change_and_an_edit_is_not(
    tmp_path: Path, env: dict[str, str]
) -> None:
    git_env = env
    repo = tmp_path
    _git(repo, git_env, "init", "-q", "-b", "main")
    _commit(repo, git_env, "base.txt", "base\n")
    _git(repo, git_env, "switch", "-qc", "lower")
    _commit(repo, git_env, "lower.txt", "lower v1\n")
    _git(repo, git_env, "switch", "-qc", "upper")
    reviewed = _commit(repo, git_env, "upper.txt", "upper\n")

    _git(repo, git_env, "switch", "-q", "lower")
    _git(repo, git_env, "commit", "-q", "--amend", "-m", "lower v2", "--allow-empty")
    _commit(repo, git_env, "lower2.txt", "more lower\n")
    restacked = _git(repo, git_env, "rebase", "-q", "--onto", "lower", reviewed + "~1", "upper")
    _ = restacked
    head = _git(repo, git_env, "rev-parse", "upper")
    lower = _git(repo, git_env, "rev-parse", "lower")
    assert head != reviewed

    patches = SubprocessPatchIds(repo, env=git_env)
    assert patches.same_change(base=lower, head=head, reviewed=reviewed, commits=1)

    edited = _commit(repo, git_env, "upper.txt", "upper, edited\n")
    assert not patches.same_change(base=lower, head=edited, reviewed=reviewed, commits=2)


def _stack(repo: Path, env: dict[str, str], upper: str) -> tuple[SubprocessPatchIds, str, str]:
    """main <- lower <- one upper commit; returns the adapter, the lower tip and the upper tip."""
    _git(repo, env, "init", "-q", "-b", "main")
    _commit(repo, env, "base.txt", "base\n")
    _git(repo, env, "switch", "-qc", "lower")
    lower = _commit(repo, env, "lower.txt", "lower\n")
    _git(repo, env, "switch", "-qc", "upper")
    return SubprocessPatchIds(repo, env=env), lower, _commit(repo, env, "code.py", upper)


def test_an_indentation_change_is_not_the_same_change(tmp_path: Path, env: dict[str, str]) -> None:
    patches, lower, reviewed = _stack(tmp_path, env, "if x:\n    a()\n    b()\n")
    _git(tmp_path, env, "reset", "-q", "--hard", lower)
    head = _commit(tmp_path, env, "code.py", "if x:\n    a()\nb()\n")
    assert not patches.same_change(base=lower, head=head, reviewed=reviewed, commits=1)


def test_an_empty_change_or_no_commits_is_never_the_same_change(
    tmp_path: Path, env: dict[str, str]
) -> None:
    patches, lower, reviewed = _stack(tmp_path, env, "x = 1\n")
    assert not patches.same_change(base=reviewed, head=reviewed, reviewed=lower, commits=0)
    assert not patches.same_change(base=lower, head=reviewed, reviewed=reviewed, commits=0)


def test_a_reviewed_commit_that_cannot_be_fetched_raises(
    tmp_path: Path, env: dict[str, str]
) -> None:
    patches, lower, head = _stack(tmp_path, env, "x = 1\n")
    with pytest.raises(subprocess.CalledProcessError):
        patches.same_change(base=lower, head=head, reviewed="c" * 40, commits=1)
