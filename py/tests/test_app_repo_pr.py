"""Behavior tests covering tau.app.repo (zero subprocess/network IO)."""

from __future__ import annotations

from pathlib import Path

import pytest

from tau.app import repo


def test_repo_get_locates_ancestor_or_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "mise.toml").write_text("", encoding="utf-8")
    (tmp_path / "schemas").mkdir()

    # Nested dir with mise.toml but no schemas/ must be skipped.
    only_mise = tmp_path / "only_mise"
    only_mise.mkdir()
    (only_mise / "mise.toml").write_text("", encoding="utf-8")
    assert repo.get(only_mise) == tmp_path

    # Nested dir with schemas/ but no mise.toml must be skipped.
    only_schemas = tmp_path / "only_schemas"
    (only_schemas / "schemas").mkdir(parents=True)
    assert repo.get(only_schemas) == tmp_path

    # Nested dir where mise.toml is a directory (not a file) must be skipped.
    dir_mise = tmp_path / "dir_mise"
    (dir_mise / "mise.toml").mkdir(parents=True)
    (dir_mise / "schemas").mkdir()
    assert repo.get(dir_mise) == tmp_path

    # repo.get() with no argument uses Path.cwd().
    monkeypatch.chdir(only_mise)
    assert repo.get() == tmp_path

    isolated = tmp_path.parent / f"{tmp_path.name}_no_root"
    isolated.mkdir(exist_ok=True)
    try:
        with pytest.raises(FileNotFoundError, match="Could not locate tau repo root"):
            repo.get(isolated)
    finally:
        isolated.rmdir()
