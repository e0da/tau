"""Executable pytest-bdd bindings for docs/specs/lefthook-tau-gates.feature."""
# pyright: reportUntypedFunctionDecorator=false, reportUnknownMemberType=false

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from tau.app.harness_hook import check as check_hook
from tau.contracts.process import Exit, Running
from tau.domain.hook import HookResult

REPO_ROOT = Path(__file__).resolve().parents[2]
scenarios(str(REPO_ROOT / "docs" / "specs" / "lefthook-tau-gates.feature"))


class _FakeGitProcess:
    def __init__(self, *, remote_url: str, branch: str) -> None:
        self._remote_url = remote_url
        self._branch = branch

    def run(
        self,
        argv: Sequence[str],
        *,
        cwd: Path | None = None,
        stdin: bytes = b"",
        env: Mapping[str, str] | None = None,
        timeout: float | None = None,
    ) -> Exit:
        del timeout
        cmd = tuple(argv)
        if cmd[:3] == ("git", "remote", "get-url"):
            return Exit(argv=cmd, status=0, stdout=f"{self._remote_url}\n".encode(), stderr=b"")
        if cmd[:3] == ("git", "symbolic-ref", "--short"):
            return Exit(argv=cmd, status=0, stdout=f"{self._branch}\n".encode(), stderr=b"")
        return Exit(argv=cmd, status=1, stdout=b"", stderr=b"")

    def tee(
        self,
        argv: Sequence[str],
        *,
        cwd: Path | None = None,
        env: Mapping[str, str] | None = None,
    ) -> Exit:
        return self.run(argv, cwd=cwd, env=env)

    def start(self, argv: Sequence[str]) -> Running:
        raise NotImplementedError


class _Ctx:
    def __init__(self) -> None:
        self.raw: str = ""
        self.proc: _FakeGitProcess | None = None
        self.result: HookResult | None = None
        self.config_text: str = ""


@pytest.fixture
def ctx() -> _Ctx:
    return _Ctx()


@given(parsers.parse('a PreToolUse Bash call "{command}" in repo "{remote}" on branch "{branch}"'))
def _hook_call(ctx: _Ctx, tmp_path: Path, command: str, remote: str, branch: str) -> None:
    ctx.proc = _FakeGitProcess(remote_url=remote, branch=branch)
    ctx.raw = json.dumps(
        {
            "hook_event_name": "PreToolUse",
            "tool_name": "Bash",
            "tool_input": {"command": command},
            "cwd": str(tmp_path),
        }
    )


@when(parsers.parse('the "{gate}" gate checks the call'))
def _run_gate(ctx: _Ctx, gate: str) -> None:
    assert ctx.proc is not None
    ctx.result = check_hook(gate, ctx.raw, process=ctx.proc)


@then(parsers.parse('the gate refuses with exit {code:d} and stderr containing "{needle}"'))
def _assert_refused(ctx: _Ctx, code: int, needle: str) -> None:
    assert ctx.result is not None
    assert ctx.result.exit_code == code
    assert needle in ctx.result.stderr


@then(parsers.parse("the gate allows with exit {code:d}"))
def _assert_allowed(ctx: _Ctx, code: int) -> None:
    assert ctx.result is not None
    assert ctx.result.exit_code == code


@given("the repository lefthook-tau.yml config")
def _read_lefthook_tau(ctx: _Ctx) -> None:
    ctx.config_text = (REPO_ROOT / "lefthook-tau.yml").read_text(encoding="utf-8")


@then(parsers.parse('it defines both "{job1}" and "{job2}" under "{hook}"'))
def _assert_jobs(ctx: _Ctx, job1: str, job2: str, hook: str) -> None:
    assert f"{hook}:" in ctx.config_text
    assert f"name: {job1}" in ctx.config_text
    assert f"name: {job2}" in ctx.config_text
    assert ctx.config_text.count("use_stdin: true") >= 2
