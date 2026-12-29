"""Unit and CLI tests for read-only A/B/C/Ready PR status table (#725)."""

from __future__ import annotations

import json
import subprocess
from typing import Any

import pytest

from tau.adapters.gh_pr import SubprocessGh
from tau.app import pr as pr_app
from tau.contracts.pr import PullRequest, Review
from tau.domain.pr_readiness import (
    TABLE_HEADER,
    TABLE_SEPARATOR,
    evaluate_approved,
    evaluate_mergeable,
    evaluate_pr_readiness,
    evaluate_readiness_table,
    evaluate_ready,
    evaluate_required_ci,
    extract_classic_required_check_names,
    extract_required_check_names,
    format_readiness_table,
    is_stacked_behind,
)
from tau.entrypoints.cli import main as cli_main


def _check_run(
    name: str,
    *,
    status: str = "COMPLETED",
    conclusion: str = "SUCCESS",
    workflow: str = "CI",
    started_at: str = "2026-01-01T00:00:00Z",
    completed_at: str = "",
) -> dict[str, object]:
    entry: dict[str, object] = {
        "__typename": "CheckRun",
        "name": name,
        "workflowName": workflow,
        "status": status,
        "conclusion": conclusion,
        "startedAt": started_at,
    }
    if completed_at:
        entry["completedAt"] = completed_at
    return entry


def _status_context(context: str, *, state: str = "SUCCESS") -> dict[str, object]:
    return {
        "__typename": "StatusContext",
        "context": context,
        "state": state,
    }


def _pr(  # noqa: PLR0913
    *,
    base: str = "main",
    base_oid: str = "base000",
    head: str = "feat/demo",
    head_oid: str = "head111",
    is_draft: bool = False,
    mergeable: str = "MERGEABLE",
    merge_state_status: str = "CLEAN",
    review_decision: str = "APPROVED",
    checks: tuple[dict[str, object], ...] = (),
) -> PullRequest:
    return PullRequest(
        author_login="alice",
        base_ref_name=base,
        base_ref_oid=base_oid,
        head_ref_name=head,
        head_ref_oid=head_oid,
        is_draft=is_draft,
        mergeable=mergeable,
        merge_state_status=merge_state_status,
        review_decision=review_decision,
        status_check_rollup=checks,
    )


class _FakeReadinessForge:
    """Read-only mock Forge that fails loudly if any mutating method is called."""

    def __init__(
        self,
        prs: dict[int, PullRequest],
        *,
        required_by_branch: dict[str, tuple[str, ...]] | None = None,
        repo: str = "acme/demo",
        error: Exception | None = None,
    ) -> None:
        self._prs = prs
        self._required_by_branch = required_by_branch or {}
        self._repo = repo
        self._error = error
        self.viewed: list[int] = []
        self.listed_authors: list[str | None] = []
        self.queried_branches: list[str] = []

    def repo_slug(self) -> str:
        return self._repo

    def view_pr(self, pr_number: int) -> PullRequest:
        self.viewed.append(pr_number)
        if self._error is not None:
            raise self._error
        return self._prs[pr_number]

    def list_open_prs(self, *, author: str | None = "@me") -> list[tuple[int, PullRequest]]:
        self.listed_authors.append(author)
        if self._error is not None:
            raise self._error
        return sorted(self._prs.items())

    def branch_required_checks(self, branch: str) -> tuple[str, ...]:
        self.queried_branches.append(branch)
        return self._required_by_branch.get(branch, ())

    def stack_prs(self, pr_number: int) -> list[int]:
        return [pr_number]

    def reviews(self, pr_number: int) -> list[Review]:
        return []

    def approve(self, pr_number: int, *, head_sha: str, body: str) -> int:
        raise AssertionError("readiness table must never call approve()")

    def mark_ready(self, pr_number: int) -> int:
        raise AssertionError("readiness table must never call mark_ready()")

    def merge_pr(self, pr_number: int, *, head_sha: str) -> int:
        raise AssertionError("readiness table must never call merge_pr()")


class TestDomainReadinessEvaluation:
    def test_all_icon_states_and_ready_combination(self) -> None:
        ready_pr = _pr(
            checks=(
                _check_run("ci", conclusion="SUCCESS"),
                _check_run("lint", conclusion="SKIPPED"),
            ),
            mergeable="MERGEABLE",
            review_decision="APPROVED",
        )
        pending_pr = _pr(
            checks=(
                _check_run("ci", status="IN_PROGRESS", conclusion=""),
                _check_run("lint", conclusion="SUCCESS"),
            ),
            mergeable="UNKNOWN",
            review_decision="REVIEW_REQUIRED",
        )
        failing_pr = _pr(
            checks=(
                _check_run("ci", conclusion="FAILURE"),
                _check_run("lint", conclusion="SUCCESS"),
            ),
            mergeable="CONFLICTING",
            review_decision="CHANGES_REQUESTED",
        )
        table = evaluate_readiness_table(
            [(10, ready_pr), (11, pending_pr), (12, failing_pr)],
            repo="acme/demo",
            required_checks=("ci", "lint"),
        )
        rendered = format_readiness_table(table)
        lines = rendered.splitlines()
        assert lines[0] == TABLE_HEADER
        assert lines[1] == TABLE_SEPARATOR
        assert lines[2] == "| #10 | ✅ | ✅ | ✅ | ✅ |"
        assert lines[3] == "| #11 | ⏳ | ⏳ | ⏳ | ⏳ |"
        assert lines[4] == "| #12 | ❌ | ❌ | ❌ | ❌ |"

    def test_cancelled_required_run_is_sticky_fail_even_when_another_run_passed(self) -> None:
        pr_same_wf = _pr(
            checks=(
                _check_run(
                    "ci",
                    conclusion="CANCELLED",
                    workflow="CI",
                    started_at="2026-01-01T00:00:00Z",
                    completed_at="2026-01-01T00:01:00Z",
                ),
                _check_run(
                    "ci",
                    conclusion="SUCCESS",
                    workflow="CI",
                    started_at="2026-01-01T00:05:00Z",
                    completed_at="2026-01-01T00:06:00Z",
                ),
            ),
        )
        state, failed, pending = evaluate_required_ci(pr_same_wf, required_checks=("ci",))
        assert state == "fail"
        assert failed == ("ci",)
        assert pending == ()

        pr_diff_wf = _pr(
            checks=(
                _check_run("ci", conclusion="SUCCESS", workflow="CI (pull_request)"),
                _check_run("ci", conclusion="CANCELLED", workflow="CI (push)"),
            ),
        )
        state2, failed2, _ = evaluate_required_ci(pr_diff_wf, required_checks=("ci",))
        assert state2 == "fail"
        assert failed2 == ("ci",)

    def test_failed_then_passed_rerun_resolves_to_pass(self) -> None:
        pr_rerun = _pr(
            checks=(
                _check_run(
                    "ci",
                    conclusion="FAILURE",
                    started_at="2026-01-01T00:00:00Z",
                    completed_at="2026-01-01T00:02:00Z",
                ),
                _check_run(
                    "ci",
                    conclusion="SUCCESS",
                    started_at="2026-01-01T00:05:00Z",
                    completed_at="2026-01-01T00:07:00Z",
                ),
            ),
        )
        state, failed, pending = evaluate_required_ci(pr_rerun, required_checks=("ci",))
        assert state == "pass"
        assert failed == ()
        assert pending == ()

        # Missing timestamps fall back to last entry order
        pr_no_ts = _pr(
            checks=(
                _check_run("ci", conclusion="FAILURE", started_at=""),
                _check_run("ci", conclusion="SUCCESS", started_at=""),
            ),
        )
        assert evaluate_required_ci(pr_no_ts, required_checks=("ci",))[0] == "pass"

    def test_stale_run_ignored_when_newer_non_stale_run_exists(self) -> None:
        pr_stale_then_pass = _pr(
            checks=(
                _check_run(
                    "ci",
                    conclusion="STALE",
                    started_at="2026-01-01T00:00:00Z",
                    completed_at="2026-01-01T00:01:00Z",
                ),
                _check_run(
                    "ci",
                    conclusion="SUCCESS",
                    started_at="2026-01-01T00:02:00Z",
                    completed_at="2026-01-01T00:03:00Z",
                ),
            ),
        )
        assert evaluate_required_ci(pr_stale_then_pass, required_checks=("ci",))[0] == "pass"

        pr_only_stale = _pr(
            checks=(_check_run("ci", conclusion="STALE", completed_at="2026-01-01T00:01:00Z"),),
        )
        assert evaluate_required_ci(pr_only_stale, required_checks=("ci",))[0] == "fail"

    def test_case_insensitive_required_check_matching(self) -> None:
        pr = _pr(
            checks=(
                _check_run("ci / tau ci", conclusion="SUCCESS"),
                _check_run("ANALYZE (PYTHON)", conclusion="SUCCESS"),
            ),
        )
        state, failed, pending = evaluate_required_ci(
            pr, required_checks=("CI / tau CI", "Analyze (python)")
        )
        assert state == "pass"
        assert failed == ()
        assert pending == ()

    def test_non_required_check_failure_does_not_fail_required_ci(self) -> None:
        pr = _pr(
            checks=(
                _check_run("ci", conclusion="SUCCESS"),
                _check_run("optional-bench", conclusion="FAILURE"),
            ),
        )
        state, failed, pending = evaluate_required_ci(pr, required_checks=("ci",))
        assert state == "pass"
        assert failed == ()
        assert pending == ()

    def test_missing_required_check_is_pending_not_vacuous_pass(self) -> None:
        pr = _pr(checks=(_check_run("ci", conclusion="SUCCESS"),))
        state, failed, pending = evaluate_required_ci(pr, required_checks=("ci", "security"))
        assert state == "pending"
        assert failed == ()
        assert pending == ("security",)

    def test_status_context_classification(self) -> None:
        pr_pass = _pr(checks=(_status_context("ci/build", state="SUCCESS"),))
        assert evaluate_required_ci(pr_pass, required_checks=("ci/build",))[0] == "pass"
        pr_pend = _pr(checks=(_status_context("ci/build", state="PENDING"),))
        assert evaluate_required_ci(pr_pend, required_checks=("ci/build",))[0] == "pending"
        pr_fail = _pr(checks=(_status_context("ci/build", state="ERROR"),))
        assert evaluate_required_ci(pr_fail, required_checks=("ci/build",))[0] == "fail"

    def test_stacked_pr_evaluates_against_default_branch_required_checks(self) -> None:
        stacked_pr = _pr(
            base="feat/parent",
            head="feat/child",
            checks=(_check_run("ci", conclusion="SUCCESS"),),
        )
        row = evaluate_pr_readiness(
            20,
            stacked_pr,
            required_checks_by_branch={"main": ("ci", "lint"), "feat/parent": ()},
            default_branch="main",
        )
        assert row.required_ci == "pending"
        assert row.pending_checks == ("lint",)
        assert row.ready == "pending"

    def test_stacked_behind_uses_merge_state_status_not_base_ref_oid(self) -> None:
        # PR targeting default_branch with mergeStateStatus=BEHIND is NOT flagged as fail
        main_behind = _pr(
            base="main",
            head="feat/parent",
            mergeable="MERGEABLE",
            merge_state_status="BEHIND",
            checks=(_check_run("ci", conclusion="SUCCESS"),),
        )
        # Stacked PR (base != default_branch) with mergeStateStatus=BEHIND IS flagged as fail
        stacked_behind = _pr(
            base="feat/parent",
            head="feat/child",
            mergeable="MERGEABLE",
            merge_state_status="BEHIND",
            checks=(_check_run("ci", conclusion="SUCCESS"),),
        )
        # Stacked PR with mergeStateStatus=CLEAN is pass even if baseRefOid != parent headRefOid
        stacked_clean = _pr(
            base="feat/parent",
            base_oid="github-current-tip-oid",
            head="feat/child2",
            mergeable="MERGEABLE",
            merge_state_status="CLEAN",
            checks=(_check_run("ci", conclusion="SUCCESS"),),
        )
        assert is_stacked_behind(main_behind, default_branch="main") is False
        assert is_stacked_behind(stacked_behind, default_branch="main") is True
        assert is_stacked_behind(stacked_clean, default_branch="main") is False

        table = evaluate_readiness_table(
            [(1, main_behind), (2, stacked_behind), (3, stacked_clean)],
            required_checks_by_branch={"main": ("ci",)},
        )
        by_num = {r.pr_number: r for r in table.rows}
        assert by_num[1].mergeable == "pass"
        assert by_num[1].needs_restack is False
        assert by_num[1].ready == "pass"
        assert by_num[2].mergeable == "fail"
        assert by_num[2].needs_restack is True
        assert by_num[2].ready == "fail"
        assert by_num[3].mergeable == "pass"
        assert by_num[3].needs_restack is False
        assert by_num[3].ready == "pass"

    def test_draft_pr_excluded_from_ready_even_when_abc_pass(self) -> None:
        draft_pr = _pr(
            is_draft=True,
            mergeable="MERGEABLE",
            review_decision="APPROVED",
            checks=(_check_run("ci", conclusion="SUCCESS"),),
        )
        table = evaluate_readiness_table([(7, draft_pr)], required_checks=("ci",))
        row = table.rows[0]
        assert row.required_ci == "pass"
        assert row.mergeable == "pass"
        assert row.approved == "pass"
        assert row.ready == "fail"
        rendered = format_readiness_table(table)
        assert "| #7 (draft) | ✅ | ✅ | ✅ | ❌ |" in rendered

    def test_evaluate_helpers_edge_cases(self) -> None:
        assert evaluate_mergeable(_pr(mergeable="MERGEABLE"), needs_restack=True) == "fail"
        assert evaluate_mergeable(_pr(mergeable="MERGEABLE", merge_state_status="DIRTY")) == "fail"
        assert evaluate_mergeable(_pr(mergeable="UNKNOWN")) == "pending"
        assert evaluate_mergeable(_pr(mergeable="")) == "pending"
        assert evaluate_mergeable(_pr(mergeable="CONFLICTING")) == "fail"
        assert evaluate_approved(_pr(review_decision="APPROVED")) == "pass"
        assert evaluate_approved(_pr(review_decision="CHANGES_REQUESTED")) == "fail"
        assert evaluate_approved(_pr(review_decision="")) == "pending"
        assert (
            evaluate_ready(required_ci="pass", mergeable="pass", approved="pending", is_draft=True)
            == "pending"
        )
        assert (
            evaluate_ready(
                required_ci="fail", mergeable="pending", approved="pending", is_draft=False
            )
            == "fail"
        )

    def test_extract_required_check_names_and_classic_protection(self) -> None:
        branch_rules: list[dict[str, Any]] = [
            {"type": "deletion"},
            {
                "type": "required_status_checks",
                "parameters": {
                    "required_status_checks": [
                        {"context": "ci / build"},
                        {"context": "lint"},
                        {"context": "CI / BUILD"},
                    ]
                },
            },
        ]
        assert extract_required_check_names(branch_rules) == ("ci / build", "lint")

        full_rulesets: list[dict[str, Any]] = [
            {
                "enforcement": "disabled",
                "target": "branch",
                "rules": [
                    {
                        "type": "required_status_checks",
                        "parameters": {"required_status_checks": [{"context": "ignored"}]},
                    }
                ],
            },
            {
                "enforcement": "active",
                "target": "tag",
                "rules": [
                    {
                        "type": "required_status_checks",
                        "parameters": {"required_status_checks": [{"context": "tag-only"}]},
                    }
                ],
            },
            {
                "enforcement": "active",
                "target": "branch",
                "rules": [
                    {
                        "type": "required_status_checks",
                        "parameters": {"required_status_checks": [{"context": "active-check"}]},
                    }
                ],
            },
        ]
        assert extract_required_check_names(full_rulesets) == ("active-check",)

        classic_payload: dict[str, Any] = {
            "contexts": ["ci / test", "lint"],
            "checks": [
                {"context": "lint", "app_id": 1},
                {"context": "security"},
            ],
        }
        assert extract_classic_required_check_names(classic_payload) == (
            "ci / test",
            "lint",
            "security",
        )


class TestSubprocessGhReadinessMethods:
    def test_list_open_prs_passes_repo_author_and_filters_forks(self) -> None:
        calls: list[list[str]] = []

        def fake_run(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
            calls.append(argv)
            payload: list[dict[str, Any]] = [
                {
                    "number": 42,
                    "author": {"login": "alice"},
                    "baseRefName": "main",
                    "baseRefOid": "abc",
                    "headRefName": "feat/x",
                    "headRefOid": "def",
                    "isCrossRepository": False,
                    "isDraft": False,
                    "mergeStateStatus": "CLEAN",
                    "mergeable": "MERGEABLE",
                    "reviewDecision": "APPROVED",
                    "state": "OPEN",
                    "statusCheckRollup": [_check_run("ci")],
                },
                {
                    "number": 99,
                    "author": {"login": "external"},
                    "baseRefName": "main",
                    "headRefName": "fork/y",
                    "isCrossRepository": True,
                    "isDraft": False,
                    "mergeable": "MERGEABLE",
                    "reviewDecision": "APPROVED",
                    "state": "OPEN",
                    "statusCheckRollup": [],
                },
            ]
            return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(payload), stderr="")

        gh = SubprocessGh(run=fake_run, repo="acme/demo")
        result = gh.list_open_prs(author="@me")
        assert [num for num, _ in result] == [42]
        assert result[0][1].head_ref_name == "feat/x"
        assert "-R" in calls[0] and "acme/demo" in calls[0]
        assert "--author" in calls[0] and "@me" in calls[0]
        assert "isCrossRepository" in calls[0][-1]

    def test_branch_required_checks_rulesets_and_classic_fallback(self) -> None:
        # 1. Rulesets present -> no classic fallback needed
        def fake_run_rulesets(
            argv: list[str], **kwargs: object
        ) -> subprocess.CompletedProcess[str]:
            assert argv == ["gh", "api", "repos/acme/demo/rules/branches/main"]
            payload = [
                {
                    "type": "required_status_checks",
                    "parameters": {"required_status_checks": [{"context": "ci"}]},
                }
            ]
            return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(payload), stderr="")

        gh_ok = SubprocessGh(run=fake_run_rulesets, repo="acme/demo")
        assert gh_ok.branch_required_checks("main") == ("ci",)

        # 2. Rulesets empty -> falls back to classic branch protection
        seen_paths: list[str] = []

        def fake_run_classic(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
            seen_paths.append(argv[2])
            if argv[2].endswith("/rules/branches/main"):
                return subprocess.CompletedProcess(argv, 0, stdout="[]", stderr="")
            assert argv[2].endswith("/branches/main/protection/required_status_checks")
            payload = {"contexts": ["legacy-ci"], "checks": [{"context": "legacy-lint"}]}
            return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(payload), stderr="")

        gh_classic = SubprocessGh(run=fake_run_classic, repo="acme/demo")
        assert gh_classic.branch_required_checks("main") == ("legacy-ci", "legacy-lint")
        assert len(seen_paths) == 2

        # 3. Both 404/403 -> gracefully returns ()
        def fake_run_unprotected(
            argv: list[str], **kwargs: object
        ) -> subprocess.CompletedProcess[str]:
            if argv[2].endswith("/rules/branches/main"):
                return subprocess.CompletedProcess(argv, 1, stdout="", stderr="HTTP 404: Not Found")
            return subprocess.CompletedProcess(argv, 1, stdout="", stderr="HTTP 403: Forbidden")

        gh_404 = SubprocessGh(run=fake_run_unprotected, repo="acme/demo")
        assert gh_404.branch_required_checks("main") == ()

    def test_invalid_repo_slug_rejected_before_api_call(self) -> None:
        called = False

        def fail_if_called(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
            nonlocal called
            called = True
            return subprocess.CompletedProcess(argv, 0, stdout="[]", stderr="")

        for bad_repo in ("not-a-slug", "owner/..", "owner/a..b", "../evil", "owner/repo/extra"):
            gh = SubprocessGh(run=fail_if_called, repo=bad_repo)
            with pytest.raises(ValueError, match="Invalid GitHub repository"):
                gh.branch_required_checks("main")
            with pytest.raises(ValueError, match="Invalid GitHub repository"):
                gh.list_open_prs()
        assert called is False


class TestAppAndCliReadinessTable:
    def test_app_check_readiness_table_markdown_and_json(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        forge = _FakeReadinessForge(
            {
                5: _pr(
                    base="main",
                    head="feat/a",
                    checks=(_check_run("ci", conclusion="SUCCESS"),),
                    mergeable="MERGEABLE",
                    review_decision="APPROVED",
                ),
                6: _pr(
                    base="feat/a",
                    head="feat/b",
                    is_draft=True,
                    checks=(_check_run("ci", conclusion="SUCCESS"),),
                    mergeable="MERGEABLE",
                    merge_state_status="CLEAN",
                    review_decision="APPROVED",
                ),
            },
            required_by_branch={"main": ("ci",), "feat/a": ()},
            repo="acme/demo",
        )
        rc = pr_app.check(readiness_table=True, repo="acme/demo", gh=forge)
        assert rc == 0
        out = capsys.readouterr().out.strip().splitlines()
        assert out == [
            TABLE_HEADER,
            TABLE_SEPARATOR,
            "| #5 | ✅ | ✅ | ✅ | ✅ |",
            "| #6 (draft) | ✅ | ✅ | ✅ | ❌ |",
        ]
        assert forge.listed_authors == ["@me"]

        rc_json = pr_app.check(
            5,
            readiness_table=True,
            as_json=True,
            repo="acme/demo",
            gh=forge,
        )
        assert rc_json == 0
        data = json.loads(capsys.readouterr().out)
        assert data["repo"] == "acme/demo"
        assert data["default_branch"] == "main"
        assert data["required_checks"] == ["ci"]
        assert len(data["rows"]) == 1
        row = data["rows"][0]
        assert row["pr_number"] == 5
        assert row["required_ci"] == "pass"
        assert row["mergeable"] == "pass"
        assert row["approved"] == "pass"
        assert row["ready"] == "pass"
        assert row["icons"] == {
            "required_ci": "✅",
            "mergeable": "✅",
            "approved": "✅",
            "ready": "✅",
        }
        assert row["failed_checks"] == []
        assert row["pending_checks"] == []

    def test_app_check_readiness_table_handles_forge_errors_cleanly(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        err_forge = _FakeReadinessForge(
            {},
            error=subprocess.CalledProcessError(1, ["gh"], stderr="HTTP 401: Unauthorized"),
        )
        rc = pr_app.check(readiness_table=True, repo="acme/demo", gh=err_forge)
        assert rc == 1
        err_out = capsys.readouterr().err
        assert "ERROR: readiness table failed: HTTP 401: Unauthorized" in err_out

        os_forge = _FakeReadinessForge({}, error=OSError("gh not found"))
        rc2 = pr_app.check(readiness_table=True, repo="acme/demo", gh=os_forge)
        assert rc2 == 1
        assert "ERROR: readiness table failed: gh not found" in capsys.readouterr().err

    def test_cli_invocation_and_fail_closed_flag_validation(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        forge = _FakeReadinessForge(
            {
                725: _pr(
                    base="main",
                    head="feat/725",
                    checks=(_check_run("ci", conclusion="SUCCESS"),),
                    mergeable="MERGEABLE",
                    review_decision="APPROVED",
                )
            },
            required_by_branch={"main": ("ci",)},
            repo="owner/target",
        )

        def _fake_gh(*, repo: str | None = None) -> _FakeReadinessForge:
            return forge

        monkeypatch.setattr("tau.app.pr.SubprocessGh", _fake_gh)

        with pytest.raises(SystemExit) as ok_md:
            cli_main(["pr", "check", "--readiness-table", "--repo", "owner/target"])
        assert ok_md.value.code == 0
        md = capsys.readouterr().out
        assert TABLE_HEADER in md
        assert "| #725 | ✅ | ✅ | ✅ | ✅ |" in md
        assert forge.listed_authors == ["@me"]

        with pytest.raises(SystemExit) as ok_json:
            cli_main(
                ["pr", "check", "725", "--readiness-table", "--repo", "owner/target", "--json"]
            )
        assert ok_json.value.code == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["repo"] == "owner/target"
        assert payload["rows"][0]["pr_number"] == 725
        assert payload["rows"][0]["ready"] == "pass"

        # Mode conflicts & invalid flag combinations all fail closed with exit code 2
        bad_invocations = [
            (["pr", "check", "725", "--readiness-table", "--ready-guard"], "at most one mode flag"),
            (
                ["pr", "check", "725", "--readiness-table", "--stack-membership"],
                "at most one mode flag",
            ),
            (
                ["pr", "check", "725", "--readiness-table", "--attack-lenses"],
                "at most one mode flag",
            ),
            (["pr", "check", "725", "--author", "@me"], "--author requires --readiness-table"),
            (
                ["pr", "check", "725", "--readiness-table", "--author", "@me"],
                "--author cannot be used with PR_NUMBER",
            ),
            (
                ["pr", "check", "--readiness-table", "--body", "hi"],
                "--readiness-table cannot be combined",
            ),
            (
                ["pr", "check", "--readiness-table", "--commit", "abc123"],
                "--readiness-table cannot be combined",
            ),
            (
                ["pr", "check", "--readiness-table", "--authority-mode", "three_principal"],
                "--readiness-table cannot be combined",
            ),
            (
                ["pr", "check", "--readiness-table", "--base-branch", "main"],
                "--readiness-table cannot be combined",
            ),
        ]
        for argv, expected_msg in bad_invocations:
            with pytest.raises(SystemExit) as exc_info:
                cli_main(argv)
            assert exc_info.value.code == 2, f"Expected exit 2 for {argv}"
            assert expected_msg in capsys.readouterr().err
