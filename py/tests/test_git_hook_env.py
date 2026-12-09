from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tau.adapters import env


def test_git_env_fixture_strips_hook_git_vars(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, git_env: dict[str, str]
) -> None:
    """Running git in a temp repo must work even when GIT_DIR/GIT_INDEX_FILE/GIT_WORK_TREE leak."""
    repo = tmp_path / "repo"
    repo.mkdir()
    with env.scope(
        {
            "GIT_DIR": str(tmp_path / "other.git"),
            "GIT_INDEX_FILE": str(tmp_path / "other.index"),
            "GIT_WORK_TREE": str(tmp_path / "other.work"),
            "GIT_OBJECT_DIRECTORY": str(tmp_path / "other.objects"),
            "GIT_COMMON_DIR": str(tmp_path / "other.common"),
            "GIT_AUTHOR_NAME": "Test Author",
        }
    ):
        monkeypatch.setenv("GIT_DIR", str(tmp_path / "other.git"))
        monkeypatch.setenv("GIT_INDEX_FILE", str(tmp_path / "other.index"))
        monkeypatch.setenv("GIT_WORK_TREE", str(tmp_path / "other.work"))
        monkeypatch.setenv("GIT_OBJECT_DIRECTORY", str(tmp_path / "other.objects"))
        monkeypatch.setenv("GIT_COMMON_DIR", str(tmp_path / "other.common"))

        from conftest import clean_git_env

        cleaned = clean_git_env()
        assert "GIT_DIR" not in cleaned
        assert "GIT_INDEX_FILE" not in cleaned
        assert "GIT_WORK_TREE" not in cleaned
        assert "GIT_OBJECT_DIRECTORY" not in cleaned
        assert "GIT_COMMON_DIR" not in cleaned
        assert cleaned.get("GIT_AUTHOR_NAME") == "Test Author"
        assert "GIT_DIR" not in git_env

        proc = subprocess.run(
            ["git", "-C", str(repo), "init"],
            env=cleaned,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr
