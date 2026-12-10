from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
HOOK_LOG = REPO_ROOT / "sh" / "hook-log"


def _repo(tmp_path: Path, git_env: dict[str, str]) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], env=git_env, check=True)
    return repo


def _run(repo: Path, git_env: dict[str, str], *command: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(HOOK_LOG), "demo", *command],
        cwd=repo,
        env=git_env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_a_failing_hook_command_keeps_its_output_in_the_git_common_dir(
    tmp_path: Path, git_env: dict[str, str]
) -> None:
    repo = _repo(tmp_path, git_env)

    proc = _run(repo, git_env, "sh", "-c", "echo to-stdout; echo to-stderr >&2; exit 3")

    assert proc.returncode == 3
    assert "to-stdout" in proc.stdout
    logs = sorted((repo / ".git" / "hook-logs").iterdir())
    assert [log.name.split("-", 1)[1].rsplit("-", 1)[0] for log in logs] == ["demo"]
    kept = logs[0].read_text()
    assert "to-stdout" in kept
    assert "to-stderr" in kept
    assert "exit 3" in kept
    assert str(logs[0]) in proc.stderr


def test_a_passing_hook_command_leaves_no_log(tmp_path: Path, git_env: dict[str, str]) -> None:
    repo = _repo(tmp_path, git_env)

    proc = _run(repo, git_env, "sh", "-c", "echo fine")

    assert proc.returncode == 0
    assert "fine" in proc.stdout
    assert list((repo / ".git" / "hook-logs").iterdir()) == []


@pytest.mark.skipif(shutil.which("lefthook") is None, reason="lefthook is a mise tool")
def test_every_pre_commit_command_runs_through_hook_log_under_its_own_name() -> None:
    dumped = subprocess.run(
        ["lefthook", "dump", "--format", "json"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    commands: dict[str, dict[str, str]] = json.loads(dumped)["pre-commit"]["commands"]

    unlogged = {
        name: spec["run"]
        for name, spec in commands.items()
        if not spec["run"].startswith(f"sh/hook-log {name} ")
    }

    assert unlogged == {}
