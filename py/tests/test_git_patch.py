"""A restack keeps a PR's patch; a real edit changes it (Gerrit's TRIVIAL_REBASE via patch-id)."""

from __future__ import annotations

import subprocess
from pathlib import Path

from tau.adapters.git_patch import SubprocessPatchIds


def _git(repo: Path, env: dict[str, str], *args: str) -> str:
    out = subprocess.run(["git", *args], cwd=repo, env=env, check=True, capture_output=True)
    return out.stdout.decode().strip()


def _commit(repo: Path, env: dict[str, str], name: str, text: str) -> str:
    (repo / name).write_text(text)
    _git(repo, env, "add", name)
    _git(repo, env, "commit", "-qm", name)
    return _git(repo, env, "rev-parse", "HEAD")


def test_a_restacked_identical_patch_is_the_same_change_and_an_edit_is_not(
    tmp_path: Path, git_env: dict[str, str]
) -> None:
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
