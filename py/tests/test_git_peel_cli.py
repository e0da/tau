"""CLI and `git-peel` wrapper tests for `tau git peel`."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from tau.entrypoints import cli, git_peel


def _clean_git_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, env=_clean_git_env(), check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def spike_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "config", "user.email", "test@example.com")
    (repo / "base.txt").write_text("base\n")
    _git(repo, "add", "base.txt")
    _git(repo, "commit", "-m", "chore: init")
    _git(repo, "switch", "-c", "spike")
    (repo / "a.txt").write_text("a\n")
    (repo / "b.txt").write_text("b\n")
    _git(repo, "add", "a.txt", "b.txt")
    _git(repo, "commit", "-m", "wip: spike")

    for key in list(os.environ):
        if key.startswith("GIT_"):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.chdir(repo)
    return repo


@pytest.fixture
def peeled_repo(spike_repo: Path, capsys: pytest.CaptureFixture[str]) -> Path:
    with pytest.raises(SystemExit) as exc:
        cli.main(["git", "peel", "new", "peel-a", "-m", "feat: peel a", "--json", "a.txt"])
    assert exc.value.code == 0
    return spike_repo


def test_tau_git_peel_cli_and_wrapper(
    peeled_repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _git(peeled_repo, "branch", "--show-current") == "spike"
    payload = json.loads(capsys.readouterr().out)
    assert payload["branch"] == "peel-a"
    assert payload["paths"] == ["a.txt"]

    with pytest.raises(SystemExit) as exc_status:
        cli.main(["git", "peel", "status", "--json"])
    assert exc_status.value.code == 0
    status_payload = json.loads(capsys.readouterr().out)
    assert status_payload["peels"] == ["peel-a"]
    assert status_payload["remaining_paths"] == ["b.txt"]

    with pytest.raises(SystemExit) as exc_wrapper:
        git_peel.main(["status"])
    assert exc_wrapper.value.code == 0


def test_review_fix_appends_and_retries(peeled_repo: Path) -> None:
    repo = peeled_repo
    original_peel = _git(repo, "rev-parse", "peel-a")
    (repo / "a.txt").write_text("updated a\n")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "-m", "fix: update a in spike")
    spike_tip = _git(repo, "rev-parse", "HEAD")

    with pytest.raises(SystemExit) as exc_fix:
        cli.main(["git", "peel", "fix", "peel-a", "a.txt"])
    assert exc_fix.value.code == 0
    assert _git(repo, "rev-parse", "peel-a^") == original_peel
    assert _git(repo, "log", "-1", "--format=%s", "peel-a") == "fix: apply peel review feedback"
    assert _git(repo, "show", "peel-a:a.txt") == "updated a"
    assert _git(repo, "branch", "--show-current") == "spike"
    assert _git(repo, "rev-parse", "HEAD") == spike_tip

    fixed_tip = _git(repo, "rev-parse", "peel-a")
    with pytest.raises(SystemExit) as exc_retry:
        cli.main(["git", "peel", "fix", "peel-a", "a.txt"])
    assert exc_retry.value.code == 0
    assert _git(repo, "rev-parse", "peel-a") == fixed_tip
    assert _git(repo, "branch", "--show-current") == "spike"


def test_review_fix_retries_deleted_and_mixed_paths(
    peeled_repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = peeled_repo
    _git(repo, "rm", "a.txt")
    _git(repo, "commit", "-m", "fix: remove a in spike")
    with pytest.raises(SystemExit) as exc_delete:
        cli.main(["git", "peel", "fix", "peel-a", "a.txt"])
    assert exc_delete.value.code == 0
    assert _git(repo, "ls-tree", "--name-only", "peel-a", "a.txt") == ""

    deleted_tip = _git(repo, "rev-parse", "peel-a")
    with pytest.raises(SystemExit) as exc_retry_delete:
        cli.main(["git", "peel", "fix", "peel-a", "a.txt"])
    assert exc_retry_delete.value.code == 0
    assert "no selected differences between peel-a and spike" in capsys.readouterr().out
    assert _git(repo, "rev-parse", "peel-a") == deleted_tip
    assert _git(repo, "branch", "--show-current") == "spike"

    (repo / "base.txt").write_text("updated base\n")
    _git(repo, "add", "base.txt")
    _git(repo, "commit", "-m", "fix: update base in spike")
    with pytest.raises(SystemExit) as exc_mixed:
        cli.main(["git", "peel", "fix", "peel-a", "a.txt", "base.txt"])
    assert exc_mixed.value.code == 0
    assert _git(repo, "rev-parse", "peel-a^") == deleted_tip
    assert _git(repo, "show", "peel-a:base.txt") == "updated base"
