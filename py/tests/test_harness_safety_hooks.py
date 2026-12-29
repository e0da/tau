"""Unit and app-boundary tests for generic harness safety checks."""

from __future__ import annotations

import io
import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from tau.app.harness_hook import check as check_hook
from tau.contracts.process import Exit, Running
from tau.domain.harness_safety import (
    evaluate_agent_repo_writes,
    evaluate_hooks_on,
    evaluate_mise_shims,
    extract_write_targets,
)
from tau.entrypoints.cli import main as cli_main


def _ok(stdout: str = "") -> tuple[int, bytes, bytes]:
    return (0, stdout.encode(), b"")


def _fail(stderr: str = "") -> tuple[int, bytes, bytes]:
    return (1, b"", stderr.encode())


class _StubProcess:
    def __init__(self, responses: Mapping[tuple[str, ...], tuple[int, bytes, bytes]]) -> None:
        self._responses = dict(responses)
        self.calls: list[tuple[tuple[str, ...], Path | None]] = []

    def run(
        self,
        argv: Sequence[str],
        *,
        cwd: Path | None = None,
        env: Mapping[str, str] | None = None,
        stdin: bytes = b"",
        timeout: float | None = None,
    ) -> Exit:
        key = tuple(argv)
        self.calls.append((key, cwd))
        status, stdout, stderr = self._responses.get(key, (1, b"", b""))
        return Exit(argv=key, status=status, stdout=stdout, stderr=stderr)

    def tee(self, argv: Sequence[str]) -> Exit:
        return self.run(argv)

    def start(self, argv: Sequence[str]) -> Running:
        raise NotImplementedError


def test_extract_write_targets_follows_cd_subshells_and_wrappers() -> None:
    cwd = Path("/work/agents/repo")
    cmd = (
        "(cd /work/canonical/repo && FOO=1 env git commit -m 'bad'); "
        "git -C ../other worktree add ../wt -b feat && "
        "git status && "
        "gt create -m 'stack' && "
        "gt log"
    )
    targets = extract_write_targets(cmd, cwd)
    assert [target_dir for _, target_dir in targets] == [
        Path("/work/canonical/repo"),
        Path("/work/agents/other"),
        Path("/work/agents/repo"),
    ]


def test_extract_write_targets_handles_unclosed_quote() -> None:
    cwd = Path("/work/canonical/repo")
    targets = extract_write_targets('git commit -m "unclosed', cwd)
    assert len(targets) == 1
    assert targets[0][1] == cwd


def test_evaluate_agent_repo_writes_allows_inside_root_and_refuses_outside() -> None:
    root = Path("/work/agents")
    assert (
        evaluate_agent_repo_writes(
            [(("git", "commit", "-m", "ok"), Path("/work/agents/tau/.git"))],
            agents_root=root,
        )
        is None
    )
    assert (
        evaluate_agent_repo_writes(
            [(("git", "commit", "-m", "ok"), None)],
            agents_root=root,
        )
        is None
    )
    refusal = evaluate_agent_repo_writes(
        [(("git", "commit", "-m", "bad"), Path("/work/canonical/tau/.git"))],
        agents_root=root,
    )
    assert refusal is not None
    assert "agent-repo" in refusal
    assert "/work/canonical/tau/.git" in refusal
    assert "/work/agents" in refusal


def test_evaluate_hooks_on_githooks_and_lefthook_modes() -> None:
    repo = Path("/work/agents/repo")
    assert (
        evaluate_hooks_on(
            repo_root=None,
            has_githooks_dir=False,
            hooks_path=None,
            has_lefthook_config=False,
            git_hooks_dir_has_lefthook=False,
        )
        is None
    )
    assert (
        evaluate_hooks_on(
            repo_root=repo,
            has_githooks_dir=True,
            hooks_path=".githooks",
            has_lefthook_config=False,
            git_hooks_dir_has_lefthook=False,
        )
        is None
    )
    assert (
        evaluate_hooks_on(
            repo_root=repo,
            has_githooks_dir=True,
            hooks_path=str(repo / ".githooks"),
            has_lefthook_config=False,
            git_hooks_dir_has_lefthook=False,
        )
        is None
    )
    githooks_err = evaluate_hooks_on(
        repo_root=repo,
        has_githooks_dir=True,
        hooks_path=None,
        has_lefthook_config=False,
        git_hooks_dir_has_lefthook=False,
    )
    assert githooks_err is not None
    assert "core.hooksPath" in githooks_err

    assert (
        evaluate_hooks_on(
            repo_root=repo,
            has_githooks_dir=False,
            hooks_path=None,
            has_lefthook_config=True,
            git_hooks_dir_has_lefthook=True,
        )
        is None
    )
    lefthook_err = evaluate_hooks_on(
        repo_root=repo,
        has_githooks_dir=False,
        hooks_path=None,
        has_lefthook_config=True,
        git_hooks_dir_has_lefthook=False,
    )
    assert lefthook_err is not None
    assert "lefthook" in lefthook_err


def test_evaluate_mise_shims_checks_dir_and_path() -> None:
    shims = Path("/home/dev/.local/share/mise/shims")
    missing = evaluate_mise_shims(
        path_value="/usr/bin:/bin",
        shims_dir=shims,
        shims_dir_exists=False,
    )
    assert missing is not None
    assert "does not exist" in missing

    absent = evaluate_mise_shims(
        path_value="/usr/bin:/bin",
        shims_dir=shims,
        shims_dir_exists=True,
    )
    assert absent is not None
    assert "not on PATH" in absent

    assert (
        evaluate_mise_shims(
            path_value=f"/usr/bin:{shims}/:/bin",
            shims_dir=shims,
            shims_dir_exists=True,
        )
        is None
    )


def test_app_check_agent_repo_blocks_canonical_and_allows_agent_root(tmp_path: Path) -> None:
    agents_root = (tmp_path / "agents").resolve()
    canonical = (tmp_path / "canonical" / "repo").resolve()
    agent_checkout = (agents_root / "repo.task").resolve()
    canonical.mkdir(parents=True)
    agent_checkout.mkdir(parents=True)

    proc = _StubProcess(
        {
            (
                "git",
                "-C",
                str(canonical),
                "rev-parse",
                "--path-format=absolute",
                "--git-common-dir",
            ): _ok(f"{canonical}/.git\n"),
            (
                "git",
                "-C",
                str(agent_checkout),
                "rev-parse",
                "--path-format=absolute",
                "--git-common-dir",
            ): _ok(f"{agents_root}/repo/.git\n"),
        }
    )

    blocked = check_hook(
        "agent-repo",
        json.dumps(
            {
                "tool_name": "Bash",
                "cwd": str(canonical),
                "agents_root": str(agents_root),
                "tool_input": {"command": "git commit -m 'oops'"},
            }
        ),
        process=proc,
    )
    assert blocked.exit_code == 1
    assert "agent-repo" in blocked.stderr

    allowed = check_hook(
        "agent-repo",
        json.dumps(
            {
                "tool_name": "Bash",
                "cwd": str(agent_checkout),
                "agents_root": str(agents_root),
                "tool_input": {"command": "git commit -m 'ok'"},
            }
        ),
        process=proc,
    )
    assert allowed.exit_code == 0

    non_bash = check_hook(
        "agent-repo",
        json.dumps(
            {
                "tool_name": "Read",
                "cwd": str(canonical),
                "agents_root": str(agents_root),
                "tool_input": {"command": "git commit -m 'ignored'"},
            }
        ),
        process=proc,
    )
    assert non_bash.exit_code == 0


def test_app_check_hooks_on_detects_missing_and_active_hooks(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / ".githooks").mkdir(parents=True)

    off_proc = _StubProcess(
        {
            ("git", "rev-parse", "--show-toplevel"): _ok(f"{repo}\n"),
            ("git", "-C", str(repo), "config", "core.hooksPath"): _fail(),
        }
    )
    off = check_hook("hooks-on", json.dumps({"cwd": str(repo)}), process=off_proc)
    assert off.exit_code == 1
    assert "core.hooksPath" in off.stderr

    on_proc = _StubProcess(
        {
            ("git", "rev-parse", "--show-toplevel"): _ok(f"{repo}\n"),
            ("git", "-C", str(repo), "config", "core.hooksPath"): _ok(".githooks\n"),
        }
    )
    on = check_hook("hooks-on", json.dumps({"cwd": str(repo)}), process=on_proc)
    assert on.exit_code == 0


def test_app_check_hooks_on_lefthook_repo(tmp_path: Path) -> None:
    repo = tmp_path / "lefthook-repo"
    hooks_dir = repo / ".git" / "hooks"
    hooks_dir.mkdir(parents=True)
    (repo / "lefthook.yml").write_text("pre-commit:\n  commands: {}\n", encoding="utf-8")

    proc = _StubProcess(
        {
            ("git", "rev-parse", "--show-toplevel"): _ok(f"{repo}\n"),
            ("git", "-C", str(repo), "config", "core.hooksPath"): _fail(),
            ("git", "-C", str(repo), "rev-parse", "--git-path", "hooks"): _ok(f"{hooks_dir}\n"),
        }
    )
    missing = check_hook("hooks-on", json.dumps({"cwd": str(repo)}), process=proc)
    assert missing.exit_code == 1
    assert "lefthook" in missing.stderr

    (hooks_dir / "pre-commit").write_text("#!/bin/sh\n# lefthook\n", encoding="utf-8")
    active = check_hook("hooks-on", json.dumps({"cwd": str(repo)}), process=proc)
    assert active.exit_code == 0


def test_app_check_mise_shims_and_cli_dispatch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    shims = tmp_path / "mise" / "shims"
    shims.mkdir(parents=True)

    missing_path_proc = _StubProcess(
        {
            ("sh", "-c", 'printf "%s" "${PATH:-}"'): _ok("/usr/bin:/bin"),
        }
    )
    res_fail = check_hook(
        "mise-shims",
        json.dumps({"cwd": str(tmp_path), "shims_dir": str(shims)}),
        process=missing_path_proc,
    )
    assert res_fail.exit_code == 1
    assert "not on PATH" in res_fail.stderr

    ok_path_proc = _StubProcess(
        {
            ("sh", "-c", 'printf "%s" "${PATH:-}"'): _ok(f"{shims}:/usr/bin"),
        }
    )
    res_ok = check_hook(
        "mise-shims",
        json.dumps({"cwd": str(tmp_path), "shims_dir": str(shims)}),
        process=ok_path_proc,
    )
    assert res_ok.exit_code == 0

    monkeypatch.setattr(
        sys,
        "stdin",
        io.StringIO(json.dumps({"cwd": str(tmp_path), "shims_dir": str(tmp_path / "absent")})),
    )
    with pytest.raises(SystemExit) as exc_info:
        cli_main(["harness-hook", "check", "mise-shims"])
    assert exc_info.value.code == 1
    assert "mise-shims" in capsys.readouterr().err


def test_extract_write_targets_unwraps_recursive_shell_c_commands() -> None:
    cwd = Path("/work/agents/repo")
    cmd = (
        'bash -c "cd /work/canonical/repo && git commit -m bad" && '
        'sh -c "git commit -m bad2" && '
        'zsh -lc "cd /work/canonical/other && git worktree add ../wt -b feat"'
    )
    targets = extract_write_targets(cmd, cwd)
    assert [target_dir for _, target_dir in targets] == [
        Path("/work/canonical/repo"),
        Path("/work/agents/repo"),
        Path("/work/canonical/other"),
    ]


def test_extract_write_targets_handles_git_cd_and_env_flag_forms() -> None:
    cwd = Path("/work/agents/repo")
    cases = [
        ("git -C/work/canonical/attached commit -m bad", Path("/work/canonical/attached")),
        ("git --git-dir=/work/canonical/eq/.git commit -m bad", Path("/work/canonical/eq")),
        ("git --git-dir /work/canonical/sp/.git commit -m bad", Path("/work/canonical/sp")),
        ("GIT_DIR=/work/canonical/env/.git git commit -m bad", Path("/work/canonical/env")),
        ("cd -P /work/canonical/cdp && git commit -m bad", Path("/work/canonical/cdp")),
        ("cd -L -- /work/canonical/cdl && git commit -m bad", Path("/work/canonical/cdl")),
        ("env -u FOO -i -C /work/canonical/envc git commit -m bad", Path("/work/canonical/envc")),
        ("env -C/work/canonical/envc2 git commit -m bad", Path("/work/canonical/envc2")),
        (
            "env -i GIT_DIR=/work/canonical/envgit/.git git commit -m bad",
            Path("/work/canonical/envgit"),
        ),
        (
            "env -C /work/canonical/envsh bash -lc 'git commit -m bad'",
            Path("/work/canonical/envsh"),
        ),
    ]
    for command, expected in cases:
        targets = extract_write_targets(command, cwd)
        assert [target_dir for _, target_dir in targets] == [expected], command


def test_evaluate_hooks_on_normalizes_githooks_path() -> None:
    repo = Path("/work/agents/repo")
    for raw_path in ("./.githooks", ".githooks/", f"{repo}/.githooks/"):
        assert (
            evaluate_hooks_on(
                repo_root=repo,
                has_githooks_dir=True,
                hooks_path=raw_path,
                has_lefthook_config=False,
                git_hooks_dir_has_lefthook=False,
            )
            is None
        ), raw_path
