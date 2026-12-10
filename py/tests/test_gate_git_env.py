"""The gate runs code from another tree; a caller's git env must not reach it."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from tau.adapters.gate_lock import run_mut_in_exported_tree

_IDENTITY = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.com",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.com",
}


def _git(repo: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")} | _IDENTITY
    return subprocess.run(
        ["git", "-C", str(repo), *args], env=env, capture_output=True, text=True, check=True
    ).stdout.strip()


def test_a_check_never_acts_on_the_repo_a_hook_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    decoy = tmp_path / "decoy"
    decoy.mkdir()
    _git(decoy, "init", "-q", "-b", "main")
    (decoy / "keep.txt").write_text("keep\n", encoding="utf-8")
    _git(decoy, "add", ".")
    _git(decoy, "commit", "-qm", "decoy")
    decoy_head = _git(decoy, "rev-parse", "HEAD")

    tree = tmp_path / "tree"
    (tree / "py" / "tests").mkdir(parents=True)
    (tree / "py" / "tests" / "test_commits.py").write_text(
        "import subprocess\n"
        "def test_commit_in_own_repo(tmp_path):\n"
        "    git = ['git', '-C', str(tmp_path), '-c', 'user.name=t', '-c', 'user.email=t@e']\n"
        "    subprocess.run(['git', 'init', '-q', str(tmp_path)], check=True)\n"
        "    (tmp_path / 'f.txt').write_text('f')\n"
        "    subprocess.run([*git, 'add', '.'], check=True)\n"
        "    subprocess.run([*git, 'commit', '-qm', 'stray'], check=True)\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("GIT_DIR", str(decoy / ".git"))
    monkeypatch.setenv("GIT_INDEX_FILE", str(decoy / ".git" / "index"))

    run_mut_in_exported_tree(tree, tmp_path / "cache")

    assert _git(decoy, "rev-parse", "HEAD") == decoy_head
    assert _git(decoy, "ls-files") == "keep.txt"
