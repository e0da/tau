"""Hermetic test isolation for the shared contextual tau config surface."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from pathlib import Path

import pytest

from tau.adapters import env
from tau.adapters.config import MANAGED_ENV_KEYS, reload_config

GIT_TEST_ENV = {
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "Test",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test",
    "GIT_COMMITTER_EMAIL": "test@example.com",
}


def clean_git_env(base: Mapping[str, str] | None = None) -> dict[str, str]:
    """Return env for git in a test repo: no inherited GIT_* and no user config, a fixed identity.

    A git hook exports GIT_DIR and GIT_INDEX_FILE, and GIT_CONFIG_* can carry core.worktree;
    either one points a test's git commands at the caller's repository.
    """
    source = env.snapshot() if base is None else base
    return {k: v for k, v in source.items() if not k.startswith("GIT_")} | GIT_TEST_ENV


@pytest.fixture
def git_env() -> dict[str, str]:
    return clean_git_env()


@pytest.fixture(autouse=True)
def _isolate_shared_config(tmp_path: Path) -> Iterator[None]:
    """Isolate shared config from host ~/.config/tau/config.toml and all managed env vars."""
    missing = tmp_path / "absent.toml"
    overrides: dict[str, str | None] = dict.fromkeys(MANAGED_ENV_KEYS, None)
    overrides["XDG_CONFIG_HOME"] = str(tmp_path)
    with env.scope(overrides):
        reload_config(config_file=missing)
        yield


_RELEASE_BUILD_STATE: dict[str, int] = {"count": 0}


@pytest.fixture(scope="session")
def built_chatgpt_release(
    tmp_path_factory: pytest.TempPathFactory,
) -> tuple[Path, Path, Path, int]:
    """Build chatgpt-export/v0.1.0 once per session and share artifacts across release tests."""
    from tau.adapters.release_build import build_python_release

    _RELEASE_BUILD_STATE["count"] += 1
    repo_root = Path(__file__).resolve().parents[2]
    base = tmp_path_factory.mktemp("release-build")
    out_dir = base / "dist"
    notes_out = base / "release-notes.md"
    formula_path, _ = build_python_release(
        repo_root,
        tag="chatgpt-export/v0.1.0",
        out_dir=out_dir,
        notes_out=notes_out,
        repo="e0da/tau",
    )
    return out_dir, notes_out, formula_path, _RELEASE_BUILD_STATE["count"]
