from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

import pytest

from tau.adapters.git_hook import GitSite, SubprocessCommand
from tau.app.repo import git_hook
from tau.contracts.git_hook import CommandResult, HookSite
from tau.domain.git_hook import log_name, trailer
from tau.entrypoints import cli

REPO_ROOT = Path(__file__).resolve().parents[2]
AT = datetime(2026, 12, 10, 7, 45, 4, 123456, tzinfo=UTC)
GIT_HOOK_RUN = "uv run --project py tau repo git-hook run"


def _site(
    log_dir: Path, *, branch: str | None = "feature", head: str | None = "a89e048"
) -> HookSite:
    return HookSite(
        log_dir=log_dir,
        worktree=Path("/w"),
        branch=branch,
        head=head,
        uptime="7:45 up 2 days, load averages: 3.85 5.83 8.42",
        at=AT,
    )


class FakeCommand:
    def __init__(self, status: int, output: bytes) -> None:
        self.result = CommandResult(status=status, output=output)
        self.ran: list[list[str]] = []

    def run(self, argv: Sequence[str]) -> CommandResult:
        self.ran.append(list(argv))
        return self.result


class FakeSite:
    def __init__(self, log_dir: Path) -> None:
        self.log_dir = log_dir
        self.kept: dict[Path, bytes] = {}

    def site(self) -> HookSite:
        return _site(self.log_dir)

    def keep(self, path: Path, data: bytes) -> None:
        self.kept[path] = data


def test_log_name_sorts_by_time_and_names_the_command() -> None:
    assert log_name("repo-check", AT) == "20261210T074504.123456Z-repo-check.log"


def test_trailer_starts_on_its_own_line_even_after_output_without_a_final_newline() -> None:
    site = _site(Path("/logs"))
    assert trailer(3, site, output=b"half a line").startswith(b"\nexit 3 ")
    assert trailer(3, site, output=b"whole line\n").startswith(b"exit 3 ")
    assert trailer(3, site, output=b"") == (
        b"exit 3 at 2026-12-10T07:45:04Z in /w on feature, head a89e048,"
        b" uptime 7:45 up 2 days, load averages: 3.85 5.83 8.42\n"
    )


def test_trailer_names_a_detached_head_and_an_unborn_branch() -> None:
    text = trailer(1, _site(Path("/logs"), branch=None, head=None), output=b"").decode()
    assert " on detached, head none, " in text


def test_a_failing_command_keeps_its_output_and_trailer() -> None:
    command = FakeCommand(3, b"out\nerr")
    site = FakeSite(Path("/logs"))

    result = git_hook.run("repo-check", ["mise", "run", "check"], command=command, site=site)

    path = Path("/logs") / "20261210T074504.123456Z-repo-check.log"
    assert command.ran == [["mise", "run", "check"]]
    assert (result.status, result.kept) == (3, path)
    assert site.kept == {path: b"out\nerr" + trailer(3, _site(Path("/logs")), output=b"out\nerr")}


def test_a_passing_command_keeps_nothing() -> None:
    site = FakeSite(Path("/logs"))

    result = git_hook.run("gitleaks", ["true"], command=FakeCommand(0, b"fine\n"), site=site)

    assert (result.status, result.kept) == (0, None)
    assert site.kept == {}


def test_subprocess_command_streams_and_returns_merged_output(
    capfd: pytest.CaptureFixture[str],
) -> None:
    result = SubprocessCommand().run(["sh", "-c", "echo one; echo two >&2; exit 4"])

    assert result.status == 4
    assert result.output.splitlines() == [b"one", b"two"]
    assert capfd.readouterr().out.splitlines() == ["one", "two"]


def _git(repo: Path, git_env: dict[str, str], *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], env=git_env, check=True, capture_output=True)


def test_git_site_reads_the_common_dir_branch_and_head(
    tmp_path: Path, git_env: dict[str, str]
) -> None:
    repo = tmp_path / "repo"
    _git(tmp_path, git_env, "init", "-q", "-b", "trunk", str(repo))
    site = GitSite(cwd=repo, env=git_env)

    unborn = site.site()
    assert (unborn.log_dir, unborn.worktree) == (repo / ".git" / "hook-logs", repo)
    assert (unborn.branch, unborn.head) == ("trunk", None)
    assert "load" in unborn.uptime

    _git(
        repo,
        git_env,
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@t",
        "commit",
        "-q",
        "--allow-empty",
        "-m",
        "x",
    )
    _git(repo, git_env, "checkout", "-q", "--detach")
    detached = site.site()
    assert detached.branch is None
    assert detached.head

    site.keep(detached.log_dir / "a.log", b"kept")
    assert (repo / ".git" / "hook-logs" / "a.log").read_bytes() == b"kept"


def test_cli_exits_with_the_commands_status_and_names_the_kept_log(
    tmp_path: Path,
    git_env: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    capfd: pytest.CaptureFixture[str],
) -> None:
    repo = tmp_path / "repo"
    _git(tmp_path, git_env, "init", "-q", str(repo))
    monkeypatch.chdir(repo)
    for key in (
        "GIT_DIR",
        "GIT_INDEX_FILE",
        "GIT_WORK_TREE",
        "GIT_OBJECT_DIRECTORY",
        "GIT_COMMON_DIR",
    ):
        monkeypatch.delenv(key, raising=False)

    with pytest.raises(SystemExit) as exit_:
        cli.main(
            ["repo", "git-hook", "run", "demo", "--", "sh", "-c", "echo out; echo err >&2; exit 3"]
        )

    assert exit_.value.code == 3
    (log,) = (repo / ".git" / "hook-logs").iterdir()
    kept = log.read_text()
    assert kept.startswith("out\nerr\nexit 3 at ")
    assert f"output kept in {log}" in capfd.readouterr().err


@pytest.mark.skipif(shutil.which("lefthook") is None, reason="lefthook is a mise tool")
def test_every_pre_commit_command_runs_through_git_hook_run_under_its_own_name() -> None:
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
        if not spec["run"].startswith(f"{GIT_HOOK_RUN} {name} -- ")
    }

    assert unlogged == {}
