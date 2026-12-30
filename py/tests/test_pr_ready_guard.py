"""Tests for #594: draft-until-reviewed PR creation and non-draft readiness guard."""

from __future__ import annotations

import pytest

from tau.app import pr as pr_app
from tau.app import stack as stack_app
from tau.contracts.pr import DraftRequiredError, NewPR, PRRef, PullRequest, Review
from tau.domain.pr_gate import REVIEW_CHECK_NAME, evaluate_ready_guard, require_draft_pr
from tau.domain.pr_hook import evaluate_ready_gate
from tau.entrypoints.cli import main as cli_main
from tau.testing.fakes.git import FakeGit
from tau.testing.fakes.stack import FakeStackTool

HEAD_SHA = "a" * 40


class _FakePulls:
    def __init__(self, prs: list[PRRef] | None = None) -> None:
        self._prs = prs or []

    def open_prs(self) -> list[PRRef]:
        return list(self._prs)

    def view_pr(self, pr_number: int) -> PullRequest:
        _ = pr_number
        return PullRequest()


class _FakeCreator:
    def __init__(self) -> None:
        self.created: list[dict[str, object]] = []

    def create_pr(self, *, title: str, body: str = "", base: str = "", draft: bool = False) -> int:
        self.created.append({"title": title, "body": body, "base": base, "draft": draft})
        return 0


class _FakeForge:
    def __init__(self, pr: PullRequest | None = None, *, error: Exception | None = None) -> None:
        self._pr = pr
        self._error = error

    def view_pr(self, pr_number: int) -> PullRequest:
        _ = pr_number
        if self._error is not None:
            raise self._error
        assert self._pr is not None
        return self._pr

    def stack_prs(self, pr_number: int) -> list[int]:
        return [pr_number]

    def reviews(self, pr_number: int) -> list[Review]:
        _ = pr_number
        return []

    def approve(self, pr_number: int, *, head_sha: str, body: str) -> int:
        _ = (pr_number, head_sha, body)
        return 0

    def mark_ready(self, pr_number: int) -> int:
        _ = pr_number
        return 0

    def merge_pr(self, pr_number: int, *, head_sha: str) -> int:
        _ = (pr_number, head_sha)
        return 0


def _check_run(
    name: str,
    *,
    status: str = "COMPLETED",
    conclusion: str = "SUCCESS",
    workflow: str = "CI",
) -> dict[str, object]:
    return {
        "__typename": "CheckRun",
        "name": name,
        "workflowName": workflow,
        "status": status,
        "conclusion": conclusion,
        "startedAt": "2026-12-20T01:00:00Z",
    }


def test_require_draft_pr_allows_draft_and_refuses_ready() -> None:
    assert require_draft_pr(True) is None
    err = require_draft_pr(False)
    assert err is not None
    assert "--draft" in err
    assert "tau pr ready" in err


def test_evaluate_ready_guard_allows_draft_pr_without_review_or_green_ci() -> None:
    draft_pr = PullRequest(
        base_ref_name="main",
        head_ref_oid=HEAD_SHA,
        is_draft=True,
        review_decision="REVIEW_REQUIRED",
        unresolved_threads=2,
        status_check_rollup=(_check_run("Repo Checks", conclusion="FAILURE"),),
    )
    assert evaluate_ready_guard(draft_pr) == []


def test_evaluate_ready_guard_refuses_unapproved_non_draft_pr() -> None:
    pr = PullRequest(
        base_ref_name="main",
        head_ref_oid=HEAD_SHA,
        is_draft=False,
        review_decision="REVIEW_REQUIRED",
        unresolved_threads=0,
        status_check_rollup=(_check_run("Repo Checks", status="IN_PROGRESS", conclusion=""),),
    )
    errors = evaluate_ready_guard(pr)
    assert errors
    assert any(REVIEW_CHECK_NAME in err for err in errors)
    assert any("gh pr ready --undo" in err for err in errors)


def test_evaluate_ready_guard_refuses_changes_requested_and_unresolved_threads() -> None:
    pr = PullRequest(
        base_ref_name="main",
        head_ref_oid=HEAD_SHA,
        is_draft=False,
        review_decision="CHANGES_REQUESTED",
        unresolved_threads=1,
    )
    errors = evaluate_ready_guard(pr)
    assert any("CHANGES_REQUESTED" in err for err in errors)
    assert any("unresolved review thread" in err for err in errors)


def test_evaluate_ready_guard_fails_closed_on_missing_head_or_unknown_threads() -> None:
    missing_head = PullRequest(
        base_ref_name="main",
        head_ref_oid="",
        is_draft=False,
        review_decision="APPROVED",
    )
    assert any("no head SHA" in err for err in evaluate_ready_guard(missing_head))

    unknown_threads = PullRequest(
        base_ref_name="main",
        head_ref_oid=HEAD_SHA,
        is_draft=False,
        review_decision="APPROVED",
        unresolved_threads=None,
    )
    assert any("unresolved review thread" in err for err in evaluate_ready_guard(unknown_threads))


def test_evaluate_ready_guard_refuses_completed_failing_ci_even_when_approved() -> None:
    pr = PullRequest(
        base_ref_name="main",
        head_ref_oid=HEAD_SHA,
        is_draft=False,
        review_decision="APPROVED",
        unresolved_threads=0,
        status_check_rollup=(
            _check_run("py-tests", status="COMPLETED", conclusion="FAILURE"),
            {"__typename": "StatusContext", "context": "lint", "state": "ERROR"},
        ),
    )
    errors = evaluate_ready_guard(pr)
    assert any("py-tests" in err and "FAILURE" in err for err in errors)
    assert any("lint" in err and "ERROR" in err for err in errors)


def test_evaluate_ready_guard_allows_approved_non_draft_pr_with_in_progress_checks() -> None:
    pr = PullRequest(
        base_ref_name="main",
        head_ref_oid=HEAD_SHA,
        is_draft=False,
        review_decision="APPROVED",
        unresolved_threads=0,
        status_check_rollup=(
            _check_run("Repo Checks", status="COMPLETED", conclusion="SUCCESS"),
            _check_run(REVIEW_CHECK_NAME, workflow=""),
            _check_run("pr-ready-guard", status="IN_PROGRESS", conclusion=""),
        ),
    )
    assert evaluate_ready_guard(pr) == []


def test_evaluate_ready_guard_supports_three_principal_mode() -> None:
    without_check = PullRequest(
        base_ref_name="main",
        head_ref_oid=HEAD_SHA,
        is_draft=False,
        review_decision="REVIEW_REQUIRED",
        unresolved_threads=0,
        status_check_rollup=(_check_run("Repo Checks"),),
    )
    errors = evaluate_ready_guard(without_check, authority_mode="three_principal")
    assert any(REVIEW_CHECK_NAME in err for err in errors)

    with_check = PullRequest(
        base_ref_name="main",
        head_ref_oid=HEAD_SHA,
        is_draft=False,
        review_decision="REVIEW_REQUIRED",
        unresolved_threads=0,
        status_check_rollup=(
            _check_run("Repo Checks"),
            _check_run(REVIEW_CHECK_NAME, workflow=""),
        ),
    )
    assert evaluate_ready_guard(with_check, authority_mode="three_principal") == []


def test_evaluate_ready_guard_rejects_invalid_authority_mode() -> None:
    pr = PullRequest(base_ref_name="main", head_ref_oid=HEAD_SHA, is_draft=False)
    errors = evaluate_ready_guard(pr, authority_mode="bogus")
    assert any("Unsupported authority_mode" in err for err in errors)


def test_evaluate_ready_guard_supports_stacked_pr_approval_at_head() -> None:
    stacked_unapproved = PullRequest(
        author_login="author-bot",
        base_ref_name="feat/layer-1",
        head_ref_oid=HEAD_SHA,
        is_draft=False,
        review_decision="",
        unresolved_threads=0,
    )
    assert evaluate_ready_guard(stacked_unapproved)

    stacked_approved = PullRequest(
        author_login="author-bot",
        base_ref_name="feat/layer-1",
        head_ref_oid=HEAD_SHA,
        is_draft=False,
        review_decision="",
        unresolved_threads=0,
        status_check_rollup=(_check_run(REVIEW_CHECK_NAME, workflow=""),),
        reviews=(
            {
                "author": {"login": "e0da-review[bot]"},
                "state": "APPROVED",
                "commit": {"oid": HEAD_SHA},
                "submittedAt": "2026-12-20T01:05:00Z",
            },
        ),
    )
    assert evaluate_ready_guard(stacked_approved) == []


@pytest.mark.parametrize(
    "command",
    [
        "gh pr create --title test",
        "gh pr create --title test --draft=false",
        "gh pr create --title test --draft=0",
        "gh pr create --title test --draft=no",
        "gh pr create --title test --draft=",
        "gh pr create --title test --draft --draft=false",
        "gh pr create --title test --draft -d=false",
        "gh pr create --title test -d -d=0",
        "gh pr create --title test --draft=False",
        "gh pr create --title test -- --draft",
        "gh pr ready 193",
    ],
)
def test_pre_tool_use_hook_refuses_non_draft_create_and_direct_ready(command: str) -> None:
    reason = evaluate_ready_gate(
        "Bash",
        command,
        remote_url="git@github.com:e0da/tau.git",
    )
    assert reason is not None


@pytest.mark.parametrize(
    "command",
    [
        "gh pr create --title test --draft",
        "gh pr create --title test -d",
        "gh pr create --title test --draft=true",
        "gh pr create --title test -d=true",
        "gh pr create --title test --draft=false --draft",
    ],
)
def test_pre_tool_use_hook_allows_draft_create(command: str) -> None:
    reason = evaluate_ready_gate(
        "Bash",
        command,
        remote_url="git@github.com:e0da/tau.git",
    )
    assert reason is None


def test_pr_create_and_stack_submit_enforce_draft_only() -> None:
    creator = _FakeCreator()
    pulls = _FakePulls()

    with pytest.raises(DraftRequiredError, match="--draft"):
        pr_app.create(NewPR(title="feat: ready", draft=False), pulls=pulls, creator=creator)
    assert creator.created == []

    assert pr_app.create(NewPR(title="feat: default draft"), pulls=pulls, creator=creator) == 0
    assert creator.created == [
        {"title": "feat: default draft", "body": "", "base": "", "draft": True}
    ]

    tool = FakeStackTool(current="feat/a")
    with pytest.raises(DraftRequiredError, match="--draft"):
        stack_app.submit(NewPR(title="feat: ready", draft=False), tool=tool)
    assert tool.submitted == []

    assert stack_app.submit(NewPR(title="feat: draft"), tool=tool) == 0
    assert len(tool.submitted) == 1


def test_pr_check_ready_guard_app_and_fail_closed(capsys: pytest.CaptureFixture[str]) -> None:
    unapproved = PullRequest(
        base_ref_name="main",
        head_ref_oid=HEAD_SHA,
        is_draft=False,
        review_decision="REVIEW_REQUIRED",
        unresolved_threads=0,
    )
    rc = pr_app.check(193, ready_guard=True, gh=_FakeForge(unapproved), git=FakeGit(()))
    assert rc == 1
    assert "PR #193" in capsys.readouterr().err

    broken_rc = pr_app.check(
        193,
        ready_guard=True,
        gh=_FakeForge(error=RuntimeError("network down")),
        git=FakeGit(()),
    )
    assert broken_rc == 1
    assert "failed to inspect PR readiness state" in capsys.readouterr().err

    draft_pr = PullRequest(base_ref_name="main", head_ref_oid=HEAD_SHA, is_draft=True)
    assert pr_app.check(193, ready_guard=True, gh=_FakeForge(draft_pr), git=FakeGit(())) == 0


def test_cli_refuses_no_draft_and_wires_ready_guard(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as create_exit:
        cli_main(["pr", "create", "--title", "feat: ready", "--no-draft"])
    assert create_exit.value.code == 1
    assert "--draft" in capsys.readouterr().err

    with pytest.raises(SystemExit) as missing_pr:
        cli_main(["pr", "check", "--ready-guard"])
    assert missing_pr.value.code == 2
    assert "PR_NUMBER is required" in capsys.readouterr().err

    calls: list[dict[str, object]] = []

    def _fake_pr_check(pr_number: int | None = None, **kwargs: object) -> int:
        calls.append({"pr_number": pr_number, **kwargs})
        return 0

    from tau import composition

    model_port = object()
    monkeypatch.setattr("tau.composition.actions.pr_check", _fake_pr_check)
    monkeypatch.setattr(composition, "system_model", lambda: model_port)
    with pytest.raises(SystemExit) as ok_exit:
        cli_main(
            [
                "pr",
                "check",
                "193",
                "--ready-guard",
                "--repo",
                "e0da/tau",
                "--authority-mode",
                "three_principal",
            ]
        )
    assert ok_exit.value.code == 0
    assert calls == [
        {
            "pr_number": 193,
            "ready_guard": True,
            "authority_mode": "three_principal",
            "body_profile": "software_pr",
            "repo": "e0da/tau",
            "system_model": model_port,
        }
    ]
