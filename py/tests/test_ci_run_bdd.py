"""Executable BDD bindings for docs/specs/ci-run.feature."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from tau.app.ci import run
from tau.domain.ci_plan import RepoKind, plan

_REPO_ROOT = Path(__file__).resolve().parents[2]
_FEATURE = _REPO_ROOT / "docs" / "specs" / "ci-run.feature"
_WORKFLOW = _REPO_ROOT / ".github" / "workflows" / "tau-ci.yml"

scenarios(str(_FEATURE))


@dataclass
class _CiContext:
    start: Path | None = None
    fail_stage: tuple[str, ...] | None = None
    fail_code: int = 0
    seen: list[tuple[str, ...]] = field(default_factory=list)
    exit_code: int | None = None
    stderr: str = ""
    workflow_text: str = ""


@pytest.fixture
def ctx() -> _CiContext:
    return _CiContext()


def _make_overlay(root: Path, mise_toml: str | None) -> Path:
    (root / "config").mkdir(parents=True, exist_ok=True)
    (root / "config" / "tau.toml").write_text("", encoding="utf-8")
    if mise_toml is not None:
        (root / "mise.toml").write_text(mise_toml, encoding="utf-8")
    return root


@given("a tau repository")
def _given_tau_repo(ctx: _CiContext) -> None:
    ctx.start = _REPO_ROOT


@given('an overlay repository with mise.toml defining `[tasks.check]` with `run = "pytest"`')
def _given_overlay_run_str(ctx: _CiContext, tmp_path: Path) -> None:
    ctx.start = _make_overlay(tmp_path, '[tasks.check]\nrun = "pytest"\n')


@given(
    'an overlay repository with mise.toml defining `[tasks.check]` with `run = ["lint", "test"]`'
)
def _given_overlay_run_list(ctx: _CiContext, tmp_path: Path) -> None:
    ctx.start = _make_overlay(tmp_path, '[tasks.check]\nrun = ["lint", "test"]\n')


@given(
    "an overlay repository with mise.toml defining `[tasks.check]` "
    'with `depends = ["lint", "test"]`'
)
def _given_overlay_depends_list(ctx: _CiContext, tmp_path: Path) -> None:
    ctx.start = _make_overlay(tmp_path, '[tasks.check]\ndepends = ["lint", "test"]\n')


@given("an overlay repository with a valid `[tasks.check]`")
def _given_overlay_valid_check(ctx: _CiContext, tmp_path: Path) -> None:
    ctx.start = _make_overlay(tmp_path, '[tasks.check]\nrun = "pytest"\n')


@given(parsers.parse("stage `{cmd}` fails with exit code {code:d}"))
def _given_stage_fails(ctx: _CiContext, cmd: str, code: int) -> None:
    ctx.fail_stage = tuple(cmd.split())
    ctx.fail_code = code


@given("an overlay repository with no mise.toml")
def _given_overlay_no_mise(ctx: _CiContext, tmp_path: Path) -> None:
    ctx.start = _make_overlay(tmp_path, None)


@given("an overlay repository with mise.toml omitting `[tasks.check]`")
def _given_overlay_no_check_task(ctx: _CiContext, tmp_path: Path) -> None:
    ctx.start = _make_overlay(tmp_path, '[tools]\npython = "3.13"\n')


@given(
    "an overlay repository with mise.toml defining `[tasks.check]` "
    "with empty `run` and empty `depends`"
)
def _given_overlay_empty_check_task(ctx: _CiContext, tmp_path: Path) -> None:
    ctx.start = _make_overlay(tmp_path, '[tasks.check]\nrun = ""\ndepends = []\n')


@given("a directory outside tau and any overlay")
def _given_outside_repo(ctx: _CiContext, tmp_path: Path) -> None:
    ctx.start = tmp_path


@given("`.github/workflows/tau-ci.yml` and the CI stage plans")
def _given_workflow_and_plans(ctx: _CiContext) -> None:
    ctx.workflow_text = _WORKFLOW.read_text(encoding="utf-8")


@when("`tau ci run` executes")
def _when_ci_run(ctx: _CiContext, capsys: pytest.CaptureFixture[str]) -> None:
    def runner(argv: tuple[str, ...]) -> int:
        ctx.seen.append(argv)
        if ctx.fail_stage is not None and argv == ctx.fail_stage:
            return ctx.fail_code
        return 0

    ctx.exit_code = run(start=ctx.start, runner=runner)
    ctx.stderr = capsys.readouterr().err


@then("the stages run in exact order:")
def _then_stages_in_order(ctx: _CiContext, datatable: list[list[str]]) -> None:
    expected = [tuple(row[0].split()) for row in datatable[1:]]
    assert ctx.seen == expected


@then(parsers.parse("only `{cmd}` is executed"))
def _then_only_stage_executed(ctx: _CiContext, cmd: str) -> None:
    assert ctx.seen == [tuple(cmd.split())]


@then("zero stages are executed")
def _then_zero_stages(ctx: _CiContext) -> None:
    assert ctx.seen == []


@then(parsers.parse("the exit code is {code:d}"))
def _then_exit_code(ctx: _CiContext, code: int) -> None:
    assert ctx.exit_code == code


@then("stderr reports an actionable diagnostic mentioning `mise.toml` and `[tasks.check]`")
def _then_stderr_mise_and_check(ctx: _CiContext) -> None:
    assert "mise.toml" in ctx.stderr
    assert "[tasks.check]" in ctx.stderr


@then("stderr reports an actionable diagnostic mentioning `[tasks.check]`")
def _then_stderr_check(ctx: _CiContext) -> None:
    assert "[tasks.check]" in ctx.stderr


@then("`.github/workflows/tau-ci.yml` invokes `tau ci run`")
def _then_workflow_invokes_tau_ci_run(ctx: _CiContext) -> None:
    assert "tau ci run" in ctx.workflow_text


@then("both `RepoKind.TAU` and `RepoKind.OVERLAY` plans include `mise run check`")
def _then_both_plans_include_mise_run_check() -> None:
    assert ("mise", "run", "check") in [s.argv for s in plan(RepoKind.TAU)]
    assert ("mise", "run", "check") in [s.argv for s in plan(RepoKind.OVERLAY)]
