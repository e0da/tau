"""Executable pytest-bdd bindings for docs/specs/pr-ready-gate.feature."""
# pyright: reportUntypedFunctionDecorator=false, reportUnknownMemberType=false

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from tau.adapters.harness import get_harness
from tau.app.harness_hook import run as run_hook
from tau.app.pr import ready
from tau.contracts.pr import PullRequest, Review
from tau.contracts.process import Exit, Running
from tau.domain.hook import HookResult
from tau.testing.fakes.git import FakeGit

REPO_ROOT = Path(__file__).resolve().parents[2]
scenarios(str(REPO_ROOT / "docs" / "specs" / "pr-ready-gate.feature"))

VALID_BODY = (
    "As a **maintainer**, I can **trust ready PRs**, so that **review time is not wasted**.\n\n"
    "## Verification\n\n- **Passing checks (Green):** `mise run check`\n\n"
    "## Defenses\n\n- Defense: none added\n\n"
    "## Principles Cited\n\n- **Prove It Works:** verified with BDD.\n"
)


class _FakeForge:
    def __init__(self, pr: PullRequest) -> None:
        self._pr = pr
        self.marked_ready: list[int] = []

    def view_pr(self, pr_number: int) -> PullRequest:
        return self._pr

    def stack_prs(self, pr_number: int) -> list[int]:
        return [pr_number]

    def reviews(self, pr_number: int) -> list[Review]:
        return []

    def approve(self, pr_number: int, *, head_sha: str, body: str) -> int:
        return 0

    def mark_ready(self, pr_number: int) -> int:
        self.marked_ready.append(pr_number)
        return 0

    def merge_pr(self, pr_number: int, *, head_sha: str) -> int:
        return 0


class _FakeProcess:
    def __init__(self, status: int, *, stdout: str = "", stderr: str = "") -> None:
        self._status = status
        self._stdout = stdout.encode()
        self._stderr = stderr.encode()
        self.calls: list[tuple[tuple[str, ...], bytes]] = []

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
        self.calls.append((tuple(argv), stdin))
        return Exit(argv=tuple(argv), status=self._status, stdout=self._stdout, stderr=self._stderr)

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
        self.forge: _FakeForge | None = None
        self.rc: int | None = None
        self.stderr: str = ""
        self.proc: _FakeProcess | None = None
        self.expected_hook_name: str = ""
        self.sent_stdin: str = ""
        self.hook_result: HookResult | None = None


@pytest.fixture
def ctx() -> _Ctx:
    return _Ctx()


@given(parsers.parse('an approved green draft PR with a valid body and mergeable "{mergeable}"'))
def _draft_pr(ctx: _Ctx, mergeable: str) -> None:
    pr = PullRequest(
        base_ref_name="main",
        head_ref_oid="a" * 40,
        is_draft=True,
        merge_state_status="DRAFT",
        mergeable=mergeable,
        review_decision="APPROVED",
        unresolved_threads=0,
        status_check_rollup=(
            {
                "__typename": "CheckRun",
                "name": "Repo Checks",
                "workflowName": "CI",
                "status": "COMPLETED",
                "conclusion": "SUCCESS",
                "startedAt": "2026-12-10T01:00:00Z",
            },
            {
                "__typename": "CheckRun",
                "name": "tau / review",
                "workflowName": "",
                "status": "COMPLETED",
                "conclusion": "SUCCESS",
                "startedAt": "2026-12-10T01:00:00Z",
            },
        ),
        body=VALID_BODY,
    )
    ctx.forge = _FakeForge(pr)


@when("tau pr ready runs on that PR")
def _run_ready(ctx: _Ctx, capsys: pytest.CaptureFixture[str]) -> None:
    assert ctx.forge is not None
    ctx.rc = ready(535, gh=ctx.forge, git=FakeGit(()))
    ctx.stderr = capsys.readouterr().err


@then("tau pr ready refuses the transition with a mergeability error")
def _assert_ready_refused(ctx: _Ctx) -> None:
    assert ctx.forge is not None
    assert ctx.rc == 1
    assert ctx.forge.marked_ready == []
    assert "merge" in ctx.stderr.lower()


@then("tau pr ready marks the PR ready")
def _assert_ready_marked(ctx: _Ctx) -> None:
    assert ctx.forge is not None
    assert ctx.rc == 0
    assert ctx.forge.marked_ready == [535]


@given(parsers.parse('lefthook exits {status:d} with stderr "{stderr}" for "{hook_name}"'))
def _lefthook_stderr(ctx: _Ctx, status: int, stderr: str, hook_name: str) -> None:
    ctx.proc = _FakeProcess(status, stderr=stderr.replace('\\"', '"'))
    ctx.expected_hook_name = hook_name


@given(parsers.parse('lefthook exits {status:d} with stdout "{stdout}" for "{hook_name}"'))
def _lefthook_stdout(ctx: _Ctx, status: int, stdout: str, hook_name: str) -> None:
    ctx.proc = _FakeProcess(status, stdout=stdout.replace('\\"', '"'))
    ctx.expected_hook_name = hook_name


@when(parsers.parse('tau hook runs for event "{event}" with harness "{harness}" and stdin "{raw}"'))
def _run_hook(ctx: _Ctx, event: str, harness: str, raw: str) -> None:
    assert ctx.proc is not None
    ctx.sent_stdin = raw.replace('\\"', '"')
    ctx.hook_result = run_hook(
        event,
        ctx.sent_stdin.encode(),
        harness=get_harness(harness),
        process=ctx.proc,
    )


@then(parsers.parse('the bridge exits {code:d} with stderr containing "{needle}"'))
def _assert_bridge_blocked(ctx: _Ctx, code: int, needle: str) -> None:
    assert ctx.hook_result is not None
    assert ctx.proc is not None
    assert ctx.hook_result.exit_code == code
    assert needle in ctx.hook_result.stderr
    assert ctx.proc.calls[0][0] == ("lefthook", "run", ctx.expected_hook_name)


@then(
    parsers.parse('the bridge exits {code:d} with stdout "{stdout}" and forwards stdin to lefthook')
)
def _assert_bridge_ok(ctx: _Ctx, code: int, stdout: str) -> None:
    assert ctx.hook_result is not None
    assert ctx.proc is not None
    assert ctx.hook_result.exit_code == code
    assert ctx.hook_result.stdout == stdout.replace('\\"', '"')
    assert ctx.proc.calls[0] == (
        ("lefthook", "run", ctx.expected_hook_name),
        ctx.sent_stdin.encode(),
    )


@then(parsers.parse('the bridge fails open with exit 0 and stderr containing "{needle}"'))
def _assert_bridge_fail_open(ctx: _Ctx, needle: str) -> None:
    assert ctx.hook_result is not None
    assert ctx.proc is not None
    assert ctx.hook_result.exit_code == 0
    assert ctx.hook_result.stdout == ""
    assert needle in ctx.hook_result.stderr
    assert ctx.proc.calls[0][0] == ("lefthook", "run", ctx.expected_hook_name)
