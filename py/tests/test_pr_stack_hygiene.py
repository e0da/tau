"""Unit tests for PR stack membership hygiene gate (#690)."""

from __future__ import annotations

import json
import subprocess

import pytest

from tau.adapters.gh_pr import SubprocessGh
from tau.app import pr as pr_app
from tau.contracts.pr import PullRequest, Review
from tau.domain.stack import pr_stack_membership_error
from tau.entrypoints.cli import main


class _FakeStackChecker:
    def __init__(self, stack_id: str | None = None, *, error: Exception | None = None) -> None:
        self._stack_id = stack_id
        self._error = error
        self.calls: list[tuple[int, str | None]] = []

    def pr_stack_id(self, pr_number: int, *, repo: str | None = None) -> str | None:
        self.calls.append((pr_number, repo))
        if self._error is not None:
            raise self._error
        return self._stack_id


class _FakeForge:
    def __init__(self, pr: PullRequest | None = None, *, error: Exception | None = None) -> None:
        self._pr = pr or PullRequest()
        self._error = error

    def view_pr(self, pr_number: int) -> PullRequest:
        _ = pr_number
        if self._error is not None:
            raise self._error
        return self._pr

    def stack_prs(self, pr_number: int) -> list[int]:
        return [pr_number]

    def reviews(self, pr_number: int) -> list[Review]:
        _ = pr_number
        return []

    def approve(self, pr_number: int, *, head_sha: str, body: str) -> int:
        _ = pr_number, head_sha, body
        return 0

    def mark_ready(self, pr_number: int) -> int:
        _ = pr_number
        return 0

    def merge_pr(self, pr_number: int, *, head_sha: str) -> int:
        _ = pr_number, head_sha
        return 0


def test_pr_stack_membership_error_allows_standalone_pr_targeting_default_branch() -> None:
    assert pr_stack_membership_error(base_branch="main", in_stack=False, pr_number=10) is None
    assert pr_stack_membership_error(base_branch="main", in_stack=True, pr_number=10) is None
    assert (
        pr_stack_membership_error(
            base_branch="trunk", default_branch="trunk", in_stack=False, pr_number=11
        )
        is None
    )


def test_pr_stack_membership_error_allows_stacked_pr_targeting_non_default_branch() -> None:
    assert (
        pr_stack_membership_error(
            base_branch="feat/parent-branch",
            in_stack=True,
            default_branch="main",
            pr_number=42,
        )
        is None
    )


def test_pr_stack_membership_error_rejects_orphaned_non_default_pr_with_remediation() -> None:
    err = pr_stack_membership_error(
        base_branch="feat/parent-branch",
        in_stack=False,
        default_branch="main",
        pr_number=42,
    )
    assert err is not None
    assert "PR #42" in err
    assert "feat/parent-branch" in err
    assert "gh stack link <pr1> <pr2> ..." in err


def test_pr_stack_membership_error_fails_closed_on_empty_base_branch() -> None:
    err = pr_stack_membership_error(base_branch="   ", in_stack=True, pr_number=43)
    assert err is not None
    assert "PR #43" in err
    assert "empty base branch" in err


def test_pr_check_stack_membership_skips_api_for_standalone_main_pr() -> None:
    checker = _FakeStackChecker(stack_id=None)
    rc = pr_app.check(
        101,
        stack_membership=True,
        base_branch="main",
        default_branch="main",
        repo="e0da/tau",
        stack_checker=checker,
    )
    assert rc == 0
    assert checker.calls == []


def test_pr_check_stack_membership_passes_for_stacked_non_main_pr() -> None:
    checker = _FakeStackChecker(stack_id="PRS_kwDOexample123")
    rc = pr_app.check(
        692,
        stack_membership=True,
        base_branch="feat/parent",
        default_branch="main",
        repo="e0da/tau",
        stack_checker=checker,
    )
    assert rc == 0
    assert checker.calls == [(692, "e0da/tau")]


def test_pr_check_stack_membership_fails_for_orphaned_non_main_pr(
    capsys: pytest.CaptureFixture[str],
) -> None:
    checker = _FakeStackChecker(stack_id=None)
    rc = pr_app.check(
        699,
        stack_membership=True,
        base_branch="feat/parent",
        default_branch="main",
        repo="e0da/tau",
        stack_checker=checker,
    )
    assert rc == 1
    assert checker.calls == [(699, "e0da/tau")]
    err = capsys.readouterr().err
    assert "PR #699" in err
    assert "gh stack link <pr1> <pr2> ..." in err


def test_pr_check_stack_membership_fails_closed_on_empty_base_branch(
    capsys: pytest.CaptureFixture[str],
) -> None:
    checker = _FakeStackChecker(stack_id="PRS_kwDOexample123")
    rc_explicit = pr_app.check(
        702,
        stack_membership=True,
        base_branch="",
        stack_checker=checker,
    )
    assert rc_explicit == 1
    assert "empty base branch" in capsys.readouterr().err

    forge = _FakeForge(PullRequest(base_ref_name=""))
    rc_from_forge = pr_app.check(
        703,
        stack_membership=True,
        gh=forge,
        stack_checker=checker,
    )
    assert rc_from_forge == 1
    assert "empty base branch" in capsys.readouterr().err
    assert checker.calls == []


def test_pr_check_stack_membership_handles_view_pr_error_and_called_process_stderr(
    capsys: pytest.CaptureFixture[str],
) -> None:
    forge = _FakeForge(
        error=subprocess.CalledProcessError(
            1, ["gh", "pr", "view", "704"], stderr="HTTP 403: Resource not accessible\n"
        )
    )
    rc_view = pr_app.check(
        704,
        stack_membership=True,
        gh=forge,
        stack_checker=_FakeStackChecker(stack_id="PRS_1"),
    )
    assert rc_view == 1
    view_err = capsys.readouterr().err
    assert "failed to resolve PR base branch" in view_err
    assert "HTTP 403: Resource not accessible" in view_err

    checker = _FakeStackChecker(
        error=subprocess.CalledProcessError(
            1, ["gh", "api", "graphql"], stderr="gh: GraphQL Forbidden\n"
        )
    )
    rc_api = pr_app.check(
        705,
        stack_membership=True,
        base_branch="feat/parent",
        default_branch="main",
        repo="e0da/tau",
        stack_checker=checker,
    )
    assert rc_api == 1
    api_err = capsys.readouterr().err
    assert "failed to verify GitHub Stack membership" in api_err
    assert "gh: GraphQL Forbidden" in api_err


def test_pr_check_stack_membership_resolves_base_branch_from_forge_when_omitted() -> None:
    checker = _FakeStackChecker(stack_id="PRS_kwDOexample456")
    forge = _FakeForge(PullRequest(base_ref_name="feat/downstack"))
    rc = pr_app.check(
        701,
        stack_membership=True,
        gh=forge,
        stack_checker=checker,
    )
    assert rc == 0
    assert checker.calls == [(701, None)]


def test_subprocess_gh_pr_stack_id_parses_graphql_and_flags() -> None:
    seen_cmds: list[list[str]] = []

    def run_stacked(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        seen_cmds.append(cmd)
        payload = {"data": {"repository": {"pullRequest": {"stack": {"id": "PRS_kwDO999"}}}}}
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload), stderr="")

    gh = SubprocessGh(run_stacked)
    assert gh.pr_stack_id(692, repo="e0da/tau") == "PRS_kwDO999"
    # Explicit owner/repo must use -f (--raw-field), while numeric n uses -F (--field).
    cmd_explicit = seen_cmds[0]
    assert cmd_explicit[cmd_explicit.index("owner=e0da") - 1] == "-f"
    assert cmd_explicit[cmd_explicit.index("repo=tau") - 1] == "-f"
    assert cmd_explicit[cmd_explicit.index("n=692") - 1] == "-F"

    # repo=None falls back to {owner}/{repo} placeholders with -F.
    assert gh.pr_stack_id(692, repo=None) == "PRS_kwDO999"
    cmd_placeholder = seen_cmds[1]
    assert cmd_placeholder[cmd_placeholder.index("owner={owner}") - 1] == "-F"
    assert cmd_placeholder[cmd_placeholder.index("repo={repo}") - 1] == "-F"
    assert cmd_placeholder[cmd_placeholder.index("n=692") - 1] == "-F"

    def run_unstacked(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        payload = {"data": {"repository": {"pullRequest": {"stack": None}}}}
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload), stderr="")

    assert SubprocessGh(run_unstacked).pr_stack_id(693, repo="e0da/tau") is None

    def run_null_pr(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        payload = {"data": {"repository": {"pullRequest": None}}}
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload), stderr="")

    with pytest.raises(RuntimeError, match="not found in GitHub GraphQL response"):
        SubprocessGh(run_null_pr).pr_stack_id(694, repo="e0da/tau")

    def run_errors(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        payload = {"errors": [{"message": "forbidden"}]}
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload), stderr="")

    with pytest.raises(RuntimeError, match="GitHub GraphQL error"):
        SubprocessGh(run_errors).pr_stack_id(695, repo="e0da/tau")


@pytest.mark.parametrize(
    "bad_repo",
    ["", "onlyowner", "a/b/c", "@evil/repo", "owner/ repo", " owner/repo", "/repo", "owner/"],
)
def test_subprocess_gh_pr_stack_id_rejects_malformed_repo(bad_repo: str) -> None:
    def fail_if_called(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        raise AssertionError(f"should not run gh for malformed repo: {cmd}")

    with pytest.raises(ValueError, match="Invalid GitHub repository"):
        SubprocessGh(fail_if_called).pr_stack_id(692, repo=bad_repo)


def test_cli_pr_check_stack_membership_default_branch_and_missing_pr_number(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as exc_ok:
        main(["pr", "check", "101", "--stack-membership", "--base-branch", "main"])
    assert exc_ok.value.code == 0

    with pytest.raises(SystemExit) as exc_bad:
        main(["pr", "check", "--stack-membership", "--base-branch", "feat/parent"])
    assert exc_bad.value.code == 2
    assert "PR_NUMBER is required" in capsys.readouterr().err
