"""Executable pytest-bdd bindings for docs/specs/pr-ready-gate.feature."""
# pyright: reportUntypedFunctionDecorator=false, reportUnknownMemberType=false

from __future__ import annotations

import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from tau.adapters.harness import get_harness
from tau.adapters.system_model.repo_extractor import RepoSystemModelExtractor
from tau.app.harness_hook import run as run_hook
from tau.app.pr import merge, ready
from tau.composition import process as build_process
from tau.contracts.pr import PullRequest, Review
from tau.contracts.process import Exit, Running
from tau.domain.attack_lenses import FalsificationEvidence
from tau.domain.hook import HookResult
from tau.domain.verdict_record import (
    VERDICT_RECORD_VERSION,
    Axis12Check,
    ModelEvidenceChecklist,
    VerdictRecord,
    pr_body_digest,
    render_verdict_record_block,
)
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
        self.merged: list[tuple[int, str]] = []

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
        self.merged.append((pr_number, head_sha))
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
        self.overlay_dir: Path | None = None
        self.non_git_dir: Path | None = None


@pytest.fixture
def ctx() -> _Ctx:
    return _Ctx()


def _make_bdd_pr(
    *,
    is_draft: bool,
    mergeable: str,
    merge_state_status: str,
    review_decision: str = "APPROVED",
    include_timeline_comment: bool = True,
) -> PullRequest:
    head_sha = "a" * 40
    verdict_summary = "Reviewer: e0da-review[bot]\n\n" + render_verdict_record_block(
        VerdictRecord(
            schema_version=VERDICT_RECORD_VERSION,
            pr_number=535,
            head_sha=head_sha,
            reviewer="e0da-review[bot]",
            reviewer_harness="cold-review",
            verdict="APPROVE",
            pr_body_sha256=pr_body_digest(VALID_BODY),
            axis_1_2=Axis12Check(checked=True, summary="Checked."),
            model_evidence_checklist=ModelEvidenceChecklist(
                model_checked=True,
                tests_verified=True,
                negative_controls_verified=True,
            ),
            axis_3_falsification=FalsificationEvidence(verdict="pass"),
            unresolved_blockers=0,
        )
    )
    reviews: tuple[dict[str, object], ...] = (
        (
            {
                "author": {"login": "e0da-review[bot]"},
                "state": "COMMENTED",
                "body": verdict_summary,
                "commit": {"oid": head_sha},
                "submittedAt": "2026-12-10T01:00:00Z",
            },
        )
        if include_timeline_comment
        else ()
    )
    return PullRequest(
        base_ref_name="main",
        head_ref_oid=head_sha,
        is_draft=is_draft,
        merge_state_status=merge_state_status,
        mergeable=mergeable,
        review_decision=review_decision,
        unresolved_threads=0,
        reviews=reviews,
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
                "headSha": head_sha,
                "output": {"summary": verdict_summary},
            },
        ),
        body=VALID_BODY,
    )


@given(parsers.parse('an approved green draft PR with a valid body and mergeable "{mergeable}"'))
def _draft_pr(ctx: _Ctx, mergeable: str) -> None:
    ctx.forge = _FakeForge(
        _make_bdd_pr(is_draft=True, mergeable=mergeable, merge_state_status="DRAFT")
    )


@given(
    parsers.parse(
        'a check-run-only three_principal draft PR with a valid body and mergeable "{mergeable}"'
    )
)
def _check_run_only_draft_pr(ctx: _Ctx, mergeable: str) -> None:
    ctx.forge = _FakeForge(
        _make_bdd_pr(
            is_draft=True,
            mergeable=mergeable,
            merge_state_status="DRAFT",
            review_decision="REVIEW_REQUIRED",
            include_timeline_comment=False,
        )
    )


@given(
    parsers.parse(
        'a green draft PR with mergeable "{mergeable}", merge state "{merge_state}", '
        'and review decision "{review_decision}"'
    )
)
def _draft_pr_with_merge_state_and_decision(
    ctx: _Ctx, mergeable: str, merge_state: str, review_decision: str
) -> None:
    ctx.forge = _FakeForge(
        _make_bdd_pr(
            is_draft=True,
            mergeable=mergeable,
            merge_state_status=merge_state,
            review_decision=review_decision,
        )
    )


@given(
    parsers.parse(
        'an approved green ready PR with mergeable "{mergeable}" and merge state "{merge_state}"'
    )
)
def _ready_pr_with_merge_state(ctx: _Ctx, mergeable: str, merge_state: str) -> None:
    ctx.forge = _FakeForge(
        _make_bdd_pr(
            is_draft=False,
            mergeable=mergeable,
            merge_state_status=merge_state,
            review_decision="APPROVED",
        )
    )


@given("an overlay checkout without schemas/system_model.cue")
def _overlay_checkout(ctx: _Ctx, tmp_path: Path) -> None:
    overlay = tmp_path / "overlay-repo"
    overlay.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(overlay)], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(overlay),
            "remote",
            "add",
            "origin",
            "https://github.com/example-org/sample-overlay.git",
        ],
        check=True,
    )
    schemas = overlay / "schemas"
    schemas.mkdir(parents=True)
    (schemas / "assurance.cue").write_text(
        "package schemas\n\noverlay_policy: #AssurancePolicy & {}\n",
        encoding="utf-8",
    )
    ctx.overlay_dir = overlay


@given("a non-git working directory without schemas/system_model.cue")
def _non_git_dir(ctx: _Ctx, tmp_path: Path) -> None:
    non_git = tmp_path / "non-git-dir"
    non_git.mkdir(parents=True)
    ctx.non_git_dir = non_git


@when("tau pr ready runs on that PR")
def _run_ready(ctx: _Ctx, capsys: pytest.CaptureFixture[str]) -> None:
    assert ctx.forge is not None
    ctx.rc = ready(535, gh=ctx.forge, git=FakeGit(()))
    ctx.stderr = capsys.readouterr().err


@when("tau pr ready runs on that PR from the overlay checkout")
def _run_ready_from_overlay(
    ctx: _Ctx,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert ctx.forge is not None
    assert ctx.overlay_dir is not None
    monkeypatch.chdir(ctx.overlay_dir)
    ctx.rc = ready(
        535,
        gh=ctx.forge,
        git=FakeGit(()),
        system_model=RepoSystemModelExtractor(process=build_process()),
    )
    ctx.stderr = capsys.readouterr().err


@when(
    parsers.parse(
        'tau pr ready runs on that PR targeting "{target_repo}" from the overlay checkout'
    )
)
def _run_ready_target_from_overlay(
    ctx: _Ctx,
    target_repo: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert ctx.forge is not None
    assert ctx.overlay_dir is not None
    monkeypatch.chdir(ctx.overlay_dir)
    ctx.rc = ready(
        535,
        gh=ctx.forge,
        git=FakeGit(()),
        repo=target_repo,
        system_model=RepoSystemModelExtractor(process=build_process()),
    )
    ctx.stderr = capsys.readouterr().err


@when(
    parsers.parse(
        'tau pr ready runs on that PR targeting "{target_repo}" from the non-git directory'
    )
)
def _run_ready_target_from_non_git(
    ctx: _Ctx,
    target_repo: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert ctx.forge is not None
    assert ctx.non_git_dir is not None
    monkeypatch.chdir(ctx.non_git_dir)
    ctx.rc = ready(
        535,
        gh=ctx.forge,
        git=FakeGit(()),
        repo=target_repo,
        system_model=RepoSystemModelExtractor(process=build_process()),
    )
    ctx.stderr = capsys.readouterr().err


@when("tau pr ready runs on that PR in review_quorum mode from the overlay checkout")
def _run_ready_review_quorum_from_overlay(
    ctx: _Ctx,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert ctx.forge is not None
    assert ctx.overlay_dir is not None
    monkeypatch.chdir(ctx.overlay_dir)
    ctx.rc = ready(
        535,
        gh=ctx.forge,
        git=FakeGit(()),
        authority_mode="review_quorum",
        system_model=RepoSystemModelExtractor(process=build_process()),
    )
    ctx.stderr = capsys.readouterr().err


@when("tau pr merge runs on that PR")
def _run_merge(ctx: _Ctx, capsys: pytest.CaptureFixture[str]) -> None:
    assert ctx.forge is not None
    ctx.rc = merge(535, gh=ctx.forge, git=FakeGit(()))
    ctx.stderr = capsys.readouterr().err


@then("tau pr ready refuses the transition with a mergeability error")
def _assert_ready_refused(ctx: _Ctx) -> None:
    assert ctx.forge is not None
    assert ctx.rc == 1
    assert ctx.forge.marked_ready == []
    assert "merge" in ctx.stderr.lower()


@then("tau pr ready refuses the transition with a review visibility error")
def _assert_ready_refused_review_visibility(ctx: _Ctx) -> None:
    assert ctx.forge is not None
    assert ctx.rc == 1
    assert ctx.forge.marked_ready == []
    assert "visible exact-head COMMENT PR review" in ctx.stderr


@then("tau pr ready refuses the transition with a missing system model error")
def _assert_ready_refused_missing_model(ctx: _Ctx) -> None:
    assert ctx.forge is not None
    assert ctx.rc == 1
    assert ctx.forge.marked_ready == []
    assert "schemas/system_model.cue" in ctx.stderr


@then("tau pr merge refuses the merge with a merge state error")
def _assert_merge_refused(ctx: _Ctx) -> None:
    assert ctx.forge is not None
    assert ctx.rc == 1
    assert ctx.forge.merged == []
    assert "clean" in ctx.stderr.lower()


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
