from __future__ import annotations

import subprocess
from pathlib import Path

import pytest


def _git(repo: Path, env: dict[str, str], *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], env=env, capture_output=True, text=True, check=True
    ).stdout.strip()


def test_git_env_keeps_a_test_repo_isolated_from_the_callers_git(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A git test touches only its own repo and identity, whatever git env and config it has."""
    from conftest import clean_git_env

    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    global_config = tmp_path / "global.gitconfig"
    global_config.write_text("[user]\n\temail = caller@example.com\n", encoding="utf-8")
    for key, value in {
        "GIT_DIR": str(tmp_path / "other.git"),
        "GIT_INDEX_FILE": str(tmp_path / "other.index"),
        "GIT_WORK_TREE": str(elsewhere),
        "GIT_COMMON_DIR": str(tmp_path / "other.common"),
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "core.worktree",
        "GIT_CONFIG_VALUE_0": str(elsewhere),
        "GIT_CONFIG_PARAMETERS": f"'core.worktree'='{elsewhere}'",
        "GIT_CONFIG_GLOBAL": str(global_config),
        "GIT_AUTHOR_EMAIL": "caller@example.com",
        "HOME": str(tmp_path),
    }.items():
        monkeypatch.setenv(key, value)
    (tmp_path / ".gitconfig").write_text(global_config.read_text(), encoding="utf-8")

    env = clean_git_env()
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, env, "init", "-q", "-b", "main")
    (repo / "a.txt").write_text("a\n", encoding="utf-8")
    _git(repo, env, "add", ".")
    _git(repo, env, "commit", "-qm", "a")

    assert _git(repo, env, "log", "-1", "--format=%ae %ce") == "test@example.com test@example.com"
    assert _git(repo, env, "ls-files") == "a.txt"
    assert list(elsewhere.iterdir()) == []
