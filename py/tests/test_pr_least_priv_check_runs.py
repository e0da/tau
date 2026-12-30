"""Causal red-green tests for least-privilege REST check-runs projection in SubprocessGh.view_pr."""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass, field

import pytest

from tau import composition
from tau.adapters.gh_pr import SubprocessGh
from tau.domain.attack_lenses import FalsificationEvidence, FalsificationHypothesis
from tau.domain.pr_gate import evaluate_pr
from tau.domain.verdict_record import (
    VERDICT_RECORD_VERSION,
    Axis12Check,
    ModelEvidenceChecklist,
    VerdictRecord,
    pr_body_digest,
    render_verdict_record_block,
)
from tau.entrypoints.cli import main

HEAD_SHA = "c" * 40
VALID_PR_BODY = (
    "As a **maintainer**, I can **read PR check runs with Checks: read**, "
    "so that **PR readiness gates work without Actions: read**.\n\n"
    "## Summary\n\n"
    "- Replace GraphQL `statusCheckRollup` in `SubprocessGh.view_pr` with REST check runs.\n\n"
    "## Verification\n\n"
    "- **Which repo?** `e0da/tau` (public base; no overlay names or private paths).\n"
    "- **Passing checks (Green):** `uv run pytest tests/test_pr_least_priv_check_runs.py`\n\n"
    "## Defenses\n\n"
    "- `py/tau/adapters/gh_pr.py:139`: Fail closed with non-empty `workflowName` when a check run "
    "comes from GitHub Actions or omits `app`, serving the Model 0023 anti-spoofing invariant.\n\n"
    "## Principles Cited\n\n"
    "- **Prove It Works:** deterministic red-green tests verify least-privilege REST projection.\n"
)


def _pr_view_payload(
    *,
    is_draft: bool = True,
    review_decision: str = "",
    head_sha: str = HEAD_SHA,
    base_ref_name: str = "main",
    head_ref_name: str = "feat/least-priv-check-runs",
    merge_state_status: str | None = None,
) -> dict[str, object]:
    effective_merge_state = (
        merge_state_status if merge_state_status is not None else ("DRAFT" if is_draft else "CLEAN")
    )
    return {
        "author": {"login": "alice"},
        "autoMergeRequest": None,
        "baseRefName": base_ref_name,
        "baseRefOid": "0" * 40,
        "body": VALID_PR_BODY,
        "commits": [{"oid": head_sha}],
        "files": [{"path": "py/tau/adapters/gh_pr.py"}],
        "headRefName": head_ref_name,
        "headRefOid": head_sha,
        "isDraft": is_draft,
        "mergeStateStatus": effective_merge_state,
        "mergeable": "MERGEABLE",
        "reviewDecision": review_decision,
        "reviews": [
            {
                "author": {"login": "e0da-review[bot]"},
                "state": "COMMENTED",
                "body": _verdict_summary(head_sha=head_sha),
                "commit": {"oid": head_sha},
                "submittedAt": "2026-12-20T01:02:05Z",
            }
        ],
        "state": "OPEN",
    }


def _threads_payload() -> dict[str, object]:
    return {
        "data": {
            "repository": {
                "pullRequest": {
                    "reviewThreads": {
                        "pageInfo": {"hasNextPage": False, "endCursor": None},
                        "nodes": [],
                    }
                }
            }
        }
    }


def _actions_check_run(
    name: str,
    *,
    status: str = "completed",
    conclusion: str | None = "success",
    started_at: str = "2026-12-20T01:00:00Z",
    completed_at: str | None = "2026-12-20T01:01:00Z",
) -> dict[str, object]:
    return {
        "id": 1001,
        "name": name,
        "status": status,
        "conclusion": conclusion,
        "started_at": started_at,
        "completed_at": completed_at,
        "details_url": "https://github.com/e0da/tau/actions/runs/1",
        "html_url": "https://github.com/e0da/tau/actions/runs/1/job/1",
        "app": {"id": 15368, "slug": "github-actions", "name": "GitHub Actions"},
    }


def _verdict_summary(pr_number: int = 42, head_sha: str = HEAD_SHA) -> str:
    return "Reviewer: e0da-review[bot]\n\n" + render_verdict_record_block(
        VerdictRecord(
            schema_version=VERDICT_RECORD_VERSION,
            pr_number=pr_number,
            head_sha=head_sha,
            reviewer="e0da-review[bot]",
            reviewer_harness="cold-review",
            verdict="APPROVE",
            pr_body_sha256=pr_body_digest(VALID_PR_BODY),
            axis_1_2=Axis12Check(checked=True, summary="Checked."),
            model_evidence_checklist=ModelEvidenceChecklist(
                model_checked=True,
                tests_verified=True,
                negative_controls_verified=True,
            ),
            axis_3_falsification=FalsificationEvidence(
                verdict="pass",
                hypotheses=tuple(
                    FalsificationHypothesis(
                        lens_id=lens_id,
                        hypothesis=f"Attempted to break {lens_id} in REST check-runs adapter.",
                        why_resisted=f"Verified fail-closed guard for {lens_id}.",
                    )
                    for lens_id in (
                        "deployment_reality",
                        "hostile_input",
                        "concurrency_crash_replay",
                        "security_trust_boundary",
                        "silent_fallback_tautology",
                    )
                ),
            ),
            unresolved_blockers=0,
        )
    )


def _review_app_check_run(
    name: str = "tau / review",
    *,
    status: str = "completed",
    conclusion: str | None = "success",
    started_at: str = "2026-12-20T01:02:00Z",
    completed_at: str | None = "2026-12-20T01:02:05Z",
) -> dict[str, object]:
    return {
        "id": 2001,
        "name": name,
        "head_sha": HEAD_SHA,
        "status": status,
        "conclusion": conclusion,
        "started_at": started_at,
        "completed_at": completed_at,
        "details_url": "https://github.com/e0da/tau/runs/2001",
        "html_url": "https://github.com/e0da/tau/runs/2001",
        "app": {"id": 999001, "slug": "e0da-review", "name": "e0da-review"},
        "output": {"summary": _verdict_summary()},
    }


@dataclass
class LeastPrivFakeGh:
    """Fake `gh` CLI that enforces least-privilege Checks: read (no Actions: read)."""

    check_runs: list[dict[str, object]] = field(default_factory=list)
    is_draft: bool = True
    review_decision: str = ""
    merge_state_status: str | None = None
    check_runs_error: str | None = None
    branch_rules: dict[str, list[dict[str, object]]] = field(default_factory=dict)
    pr_views: dict[int, dict[str, object]] = field(default_factory=dict)
    open_pulls_rest: list[dict[str, object]] = field(default_factory=list)
    check_runs_by_sha: dict[str, list[dict[str, object]]] = field(default_factory=dict)
    calls: list[list[str]] = field(default_factory=list)
    marked_ready: list[int] = field(default_factory=list)
    merged: list[int] = field(default_factory=list)

    def _handle_pr_view(self, argv: list[str], *, check: bool) -> subprocess.CompletedProcess[str]:
        fields = argv[argv.index("--json") + 1].split(",")
        if "statusCheckRollup" in fields:
            err = (
                "GraphQL: Resource not accessible by integration "
                "(repository.pullRequest.commits.nodes.commit.statusCheckRollup."
                "contexts.nodes.checkSuite.workflowRun)"
            )
            if check:
                raise subprocess.CalledProcessError(1, argv, output="", stderr=err)
            return subprocess.CompletedProcess(argv, 1, stdout="", stderr=err)
        pr_num = int(argv[3])
        if pr_num in self.pr_views:
            payload = self.pr_views[pr_num]
        else:
            payload = _pr_view_payload(
                is_draft=self.is_draft,
                review_decision=self.review_decision,
                merge_state_status=self.merge_state_status,
            )
        return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(payload), stderr="")

    def _handle_paginate(self, argv: list[str], *, check: bool) -> subprocess.CompletedProcess[str]:
        path = argv[3]
        if path.startswith("repos/") and "/pulls?state=open" in path:
            items = self.open_pulls_rest or [
                {
                    "number": 42,
                    "head": {
                        "ref": "feat/least-priv-check-runs",
                        "repo": {"full_name": "e0da/tau"},
                    },
                    "base": {"ref": "main", "repo": {"full_name": "e0da/tau"}},
                }
            ]
            ndjson = "\n".join(json.dumps(item) for item in items) + "\n"
            return subprocess.CompletedProcess(argv, 0, stdout=ndjson, stderr="")
        if "/commits/" not in path or "/check-runs?per_page=100" not in path:
            raise AssertionError(f"Unexpected paginated path: {path}")
        if self.check_runs_error is not None:
            if check:
                raise subprocess.CalledProcessError(
                    1, argv, output="", stderr=self.check_runs_error
                )
            return subprocess.CompletedProcess(argv, 1, stdout="", stderr=self.check_runs_error)
        sha = path.split("/commits/", 1)[1].split("/check-runs", 1)[0]
        runs = self.check_runs_by_sha.get(sha, self.check_runs)
        ndjson = "\n".join(json.dumps(item) for item in runs)
        return subprocess.CompletedProcess(argv, 0, stdout=ndjson, stderr="")

    def _handle_branch_rules(self, argv: list[str]) -> subprocess.CompletedProcess[str]:
        path = argv[2]
        if "/rules/branches/" in path:
            branch = path.split("/rules/branches/", 1)[1]
            rules = self.branch_rules.get(branch, [])
            return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(rules), stderr="")
        if "/protection/required_status_checks" in path:
            return subprocess.CompletedProcess(
                argv, 1, stdout="", stderr="HTTP 403: Resource not accessible by integration"
            )
        raise AssertionError(f"Unexpected gh api path: {path}")

    def _handle_api(self, argv: list[str], *, check: bool) -> subprocess.CompletedProcess[str]:
        if argv[:3] == ["gh", "api", "graphql"]:
            return subprocess.CompletedProcess(
                argv, 0, stdout=json.dumps(_threads_payload()), stderr=""
            )
        if argv[:3] == ["gh", "api", "--paginate"]:
            return self._handle_paginate(argv, check=check)
        return self._handle_branch_rules(argv)

    def __call__(
        self,
        argv: list[str],
        *,
        text: bool = True,
        capture_output: bool = True,
        env: dict[str, str] | None = None,
        check: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(argv))
        prefix = tuple(argv[:3])
        if prefix == ("gh", "pr", "view"):
            return self._handle_pr_view(argv, check=check)
        if argv[:2] == ["gh", "api"]:
            return self._handle_api(argv, check=check)
        if prefix == ("gh", "pr", "ready"):
            self.marked_ready.append(int(argv[3]))
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
        if prefix == ("gh", "pr", "merge"):
            self.merged.append(int(argv[3]))
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
        raise AssertionError(f"Unexpected gh invocation: {argv}")


def test_view_pr_and_tau_pr_ready_succeed_without_status_check_rollup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Given a least-privilege token without Actions: read (rejecting statusCheckRollup),
    When SubprocessGh.view_pr and `tau pr ready 42` run,
    Then check runs are fetched via paginated REST check-runs and `tau pr ready 42` succeeds."""
    fake_gh = LeastPrivFakeGh(
        check_runs=[
            _actions_check_run("Repo Checks"),
            _review_app_check_run("tau / review"),
        ]
    )
    gh = SubprocessGh(run=fake_gh, repo="e0da/tau")

    pr = gh.view_pr(42)
    assert len(pr.status_check_rollup) == 2
    assert pr.status_check_rollup[0] == {
        "__typename": "CheckRun",
        "name": "Repo Checks",
        "workflowName": "GitHub Actions",
        "appId": 15368,
        "status": "COMPLETED",
        "conclusion": "SUCCESS",
        "startedAt": "2026-12-20T01:00:00Z",
        "completedAt": "2026-12-20T01:01:00Z",
        "detailsUrl": "https://github.com/e0da/tau/actions/runs/1",
    }
    assert pr.status_check_rollup[1] == {
        "__typename": "CheckRun",
        "name": "tau / review",
        "workflowName": "",
        "appId": 999001,
        "appSlug": "e0da-review",
        "status": "COMPLETED",
        "conclusion": "SUCCESS",
        "startedAt": "2026-12-20T01:02:00Z",
        "completedAt": "2026-12-20T01:02:05Z",
        "detailsUrl": "https://github.com/e0da/tau/runs/2001",
        "headSha": HEAD_SHA,
        "output": {"summary": _verdict_summary()},
    }

    def _forge(**_kwargs: object) -> SubprocessGh:
        return gh

    monkeypatch.setattr(composition, "pr_authority_mode", lambda: "three_principal")
    monkeypatch.setattr(composition, "pr_forge", _forge)
    monkeypatch.setattr(composition, "pr_integrator_principal", lambda: "principal.integrator_app")

    with pytest.raises(SystemExit) as exc_info:
        main(["pr", "ready", "42", "--repo", "e0da/tau"])
    assert exc_info.value.code == 0
    assert fake_gh.marked_ready == [42]
    assert any(
        cmd[:3] == ["gh", "api", "--paginate"]
        and f"repos/e0da/tau/commits/{HEAD_SHA}/check-runs?per_page=100" in cmd[3]
        for cmd in fake_gh.calls
    )


def test_view_pr_fails_closed_when_check_runs_missing_pending_or_failing(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Missing, pending, or failing REST check runs fail closed in evaluate_pr and tau pr ready."""
    empty_gh = SubprocessGh(run=LeastPrivFakeGh(check_runs=[]), repo="e0da/tau")
    empty_pr = empty_gh.view_pr(42)
    empty_errors = evaluate_pr(empty_pr, allow_draft=True, authority_mode="three_principal")
    assert any("no CI checks reported on this head" in err for err in empty_errors)

    pending_gh = SubprocessGh(
        run=LeastPrivFakeGh(
            check_runs=[
                _actions_check_run("Repo Checks", status="in_progress", conclusion=None),
                _review_app_check_run("tau / review"),
            ]
        ),
        repo="e0da/tau",
    )
    pending_errors = evaluate_pr(
        pending_gh.view_pr(42), allow_draft=True, authority_mode="three_principal"
    )
    assert any("Repo Checks" in err and "IN_PROGRESS" in err for err in pending_errors)

    failing_fake = LeastPrivFakeGh(
        check_runs=[
            _actions_check_run("Repo Checks", conclusion="failure"),
            _review_app_check_run("tau / review"),
        ]
    )
    failing_gh = SubprocessGh(run=failing_fake, repo="e0da/tau")

    def _failing_forge(**_kwargs: object) -> SubprocessGh:
        return failing_gh

    monkeypatch.setattr(composition, "pr_authority_mode", lambda: "three_principal")
    monkeypatch.setattr(composition, "pr_forge", _failing_forge)
    monkeypatch.setattr(composition, "pr_integrator_principal", lambda: "principal.integrator_app")

    with pytest.raises(SystemExit) as exc_info:
        main(["pr", "ready", "42", "--repo", "e0da/tau"])
    assert exc_info.value.code == 1
    assert failing_fake.marked_ready == []
    assert "finished with FAILURE" in capsys.readouterr().err


def test_view_pr_prevents_workflow_job_and_missing_app_spoofing_review_app_check_run() -> None:
    """A GitHub Actions job or missing-app check run named 'tau / review' fails closed."""
    spoofed = SubprocessGh(
        run=LeastPrivFakeGh(
            check_runs=[
                _actions_check_run("Repo Checks"),
                _actions_check_run("tau / review"),
            ]
        ),
        repo="e0da/tau",
    )
    pr = spoofed.view_pr(42)
    errors = evaluate_pr(pr, allow_draft=True, authority_mode="three_principal")
    assert any("required 'tau / review' Check Run has not passed" in err for err in errors)

    missing_app = _review_app_check_run("tau / review")
    missing_app.pop("app")
    pr_missing_app = SubprocessGh(
        run=LeastPrivFakeGh(check_runs=[_actions_check_run("Repo Checks"), missing_app]),
        repo="e0da/tau",
    ).view_pr(42)
    assert pr_missing_app.status_check_rollup[1]["workflowName"] == "unknown"
    errors_missing = evaluate_pr(pr_missing_app, allow_draft=True, authority_mode="three_principal")
    assert any("required 'tau / review' Check Run has not passed" in err for err in errors_missing)


def test_view_pr_paginates_over_100_check_runs_and_fails_closed_on_api_error() -> None:
    """More than 100 check runs are preserved without truncation; REST errors fail closed."""
    many_runs = [_actions_check_run(f"job-{idx}") for idx in range(104)]
    many_runs.append(_actions_check_run("job-104", conclusion="failure"))
    many_runs.append(_review_app_check_run("tau / review"))
    gh_many = SubprocessGh(run=LeastPrivFakeGh(check_runs=many_runs), repo="e0da/tau")
    pr_many = gh_many.view_pr(42)
    assert len(pr_many.status_check_rollup) == 106
    errors = evaluate_pr(pr_many, allow_draft=True, authority_mode="three_principal")
    assert any("job-104" in err and "FAILURE" in err for err in errors)

    gh_denied = SubprocessGh(
        run=LeastPrivFakeGh(
            check_runs_error="gh: Resource not accessible by integration (HTTP 403)"
        ),
        repo="e0da/tau",
    )
    with pytest.raises(subprocess.CalledProcessError):
        gh_denied.view_pr(42)


def test_view_pr_orders_descending_rest_check_runs_by_id_ascending() -> None:
    """REST returns descending id; sorting ascending prevents same-second false pass."""
    same_ts = "2026-12-30T03:59:00Z"
    newer_failed = {
        **_review_app_check_run("tau / review"),
        "id": 200,
        "conclusion": "failure",
        "started_at": same_ts,
        "completed_at": same_ts,
    }
    older_passed = {
        **_review_app_check_run("tau / review"),
        "id": 100,
        "conclusion": "success",
        "started_at": same_ts,
        "completed_at": same_ts,
    }
    gh = SubprocessGh(
        run=LeastPrivFakeGh(
            check_runs=[
                _actions_check_run("Repo Checks"),
                newer_failed,
                older_passed,
            ]
        ),
        repo="e0da/tau",
    )
    pr = gh.view_pr(42)
    errors = evaluate_pr(pr, allow_draft=True, authority_mode="three_principal")
    assert any("tau / review" in err for err in errors)

    # Null started_at timestamps also sort by id ascending so a newer failure/queued run wins.
    null_newer_failed = {
        **_review_app_check_run("tau / review"),
        "id": 201,
        "status": "completed",
        "conclusion": "failure",
        "started_at": None,
        "completed_at": None,
    }
    null_older_passed = {
        **_review_app_check_run("tau / review"),
        "id": 101,
        "status": "completed",
        "conclusion": "success",
        "started_at": None,
        "completed_at": None,
    }
    pr_null = SubprocessGh(
        run=LeastPrivFakeGh(
            check_runs=[
                _actions_check_run("Repo Checks"),
                null_newer_failed,
                null_older_passed,
            ]
        ),
        repo="e0da/tau",
    ).view_pr(42)
    errors_null = evaluate_pr(pr_null, allow_draft=True, authority_mode="three_principal")
    assert any("tau / review" in err for err in errors_null)

    zero_app_id = {
        **_review_app_check_run("tau / review"),
        "id": 300,
        "app": {"id": 0},
    }
    pr_zero = SubprocessGh(
        run=LeastPrivFakeGh(check_runs=[_actions_check_run("Repo Checks"), zero_app_id]),
        repo="e0da/tau",
    ).view_pr(42)
    review_entry = next(c for c in pr_zero.status_check_rollup if c["name"] == "tau / review")
    assert review_entry["workflowName"] == "unknown"


def _required_status_rule(*checks: dict[str, object]) -> list[dict[str, object]]:
    return [
        {
            "type": "required_status_checks",
            "parameters": {"required_status_checks": list(checks)},
        }
    ]


def _wire_cli_forge(monkeypatch: pytest.MonkeyPatch, gh: SubprocessGh) -> None:
    def _forge(**_kwargs: object) -> SubprocessGh:
        return gh

    monkeypatch.setattr(composition, "pr_authority_mode", lambda: "three_principal")
    monkeypatch.setattr(composition, "pr_forge", _forge)
    monkeypatch.setattr(composition, "pr_integrator_principal", lambda: "principal.integrator_app")


def test_composed_825_772_ready_and_merge_guards(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Composed #825+#772 production-path tests:
    1. Unobserved required legacy StatusContext on BLOCKED+REVIEW_REQUIRED -> refuses ready.
    2. BLOCKED without REVIEW_REQUIRED -> refuses ready.
    3. All required checks observed & passing on BLOCKED+REVIEW_REQUIRED -> succeeds ready.
    4. Ready PR with BLOCKED -> tau pr merge refuses with 'must be CLEAN'.
    """
    # 1. Negative: unobserved required legacy status context on main
    unobserved_fake = LeastPrivFakeGh(
        check_runs=[
            _actions_check_run("ci / tau CI"),
            _review_app_check_run("tau / review"),
        ],
        is_draft=True,
        review_decision="REVIEW_REQUIRED",
        merge_state_status="BLOCKED",
        branch_rules={
            "main": _required_status_rule(
                {"context": "ci / tau CI", "integration_id": 15368},
                {"context": "tau / review", "integration_id": 999001},
                {"context": "legacy/required-status", "integration_id": None},
            )
        },
    )
    _wire_cli_forge(monkeypatch, SubprocessGh(run=unobserved_fake, repo="e0da/tau"))
    with pytest.raises(SystemExit) as exc_unobserved:
        main(["pr", "ready", "42", "--repo", "e0da/tau"])
    assert exc_unobserved.value.code == 1
    assert unobserved_fake.marked_ready == []
    err_unobserved = capsys.readouterr().err
    assert "legacy/required-status" in err_unobserved
    assert "not observed" in err_unobserved

    # 2. Negative: BLOCKED without REVIEW_REQUIRED (e.g. APPROVED or empty)
    for bad_decision in ("APPROVED", ""):
        blocked_fake = LeastPrivFakeGh(
            check_runs=[
                _actions_check_run("ci / tau CI"),
                _review_app_check_run("tau / review"),
            ],
            is_draft=True,
            review_decision=bad_decision,
            merge_state_status="BLOCKED",
            branch_rules={
                "main": _required_status_rule(
                    {"context": "ci / tau CI", "integration_id": 15368},
                    {"context": "tau / review", "integration_id": 999001},
                )
            },
        )
        _wire_cli_forge(monkeypatch, SubprocessGh(run=blocked_fake, repo="e0da/tau"))
        with pytest.raises(SystemExit) as exc_blocked:
            main(["pr", "ready", "42", "--repo", "e0da/tau"])
        assert exc_blocked.value.code == 1
        assert blocked_fake.marked_ready == []
        assert "REVIEW_REQUIRED" in capsys.readouterr().err

    # 3. Positive: all required checks observed & passing on BLOCKED+REVIEW_REQUIRED
    ok_fake = LeastPrivFakeGh(
        check_runs=[
            _actions_check_run("ci / tau CI"),
            _review_app_check_run("tau / review"),
        ],
        is_draft=True,
        review_decision="REVIEW_REQUIRED",
        merge_state_status="BLOCKED",
        branch_rules={
            "main": _required_status_rule(
                {"context": "ci / tau CI", "integration_id": 15368},
                {"context": "tau / review", "integration_id": 999001},
            )
        },
    )
    _wire_cli_forge(monkeypatch, SubprocessGh(run=ok_fake, repo="e0da/tau"))
    with pytest.raises(SystemExit) as exc_ok:
        main(["pr", "ready", "42", "--repo", "e0da/tau"])
    assert exc_ok.value.code == 0
    assert ok_fake.marked_ready == [42]

    # 4. Merge refusal: ready PR with mergeStateStatus=BLOCKED -> tau pr merge refuses
    merge_fake = LeastPrivFakeGh(
        check_runs=[
            _actions_check_run("ci / tau CI"),
            _review_app_check_run("tau / review"),
        ],
        is_draft=False,
        review_decision="APPROVED",
        merge_state_status="BLOCKED",
        branch_rules={
            "main": _required_status_rule(
                {"context": "ci / tau CI", "integration_id": 15368},
                {"context": "tau / review", "integration_id": 999001},
            )
        },
    )
    _wire_cli_forge(monkeypatch, SubprocessGh(run=merge_fake, repo="e0da/tau"))
    with pytest.raises(SystemExit) as exc_merge:
        main(["pr", "merge", "42"])
    assert exc_merge.value.code == 1
    assert merge_fake.merged == []
    assert "must be clean" in capsys.readouterr().err.lower()


def test_composed_stacked_pr_resolves_trunk_required_checks_and_refuses_unobserved(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Stacked PR #2 (unprotected base) resolves required checks from stack trunk (main)."""
    sha1 = "1" * 40
    sha2 = "2" * 40
    fake_gh = LeastPrivFakeGh(
        open_pulls_rest=[
            {
                "number": 1,
                "head": {"ref": "feat/pr1", "repo": {"full_name": "e0da/tau"}},
                "base": {"ref": "main", "repo": {"full_name": "e0da/tau"}},
            },
            {
                "number": 2,
                "head": {"ref": "feat/pr2", "repo": {"full_name": "e0da/tau"}},
                "base": {"ref": "feat/pr1", "repo": {"full_name": "e0da/tau"}},
            },
        ],
        pr_views={
            1: _pr_view_payload(
                is_draft=False,
                review_decision="REVIEW_REQUIRED",
                head_sha=sha1,
                base_ref_name="main",
                head_ref_name="feat/pr1",
                merge_state_status="BLOCKED",
            ),
            2: _pr_view_payload(
                is_draft=True,
                review_decision="REVIEW_REQUIRED",
                head_sha=sha2,
                base_ref_name="feat/pr1",
                head_ref_name="feat/pr2",
                merge_state_status="BLOCKED",
            ),
        },
        check_runs_by_sha={
            sha1: [
                _actions_check_run("ci / tau CI"),
                _review_app_check_run("tau / review"),
            ],
            sha2: [
                _actions_check_run("ci / tau CI"),
                _review_app_check_run("tau / review"),
            ],
        },
        branch_rules={
            "main": _required_status_rule(
                {"context": "ci / tau CI", "integration_id": 15368},
                {"context": "tau / review", "integration_id": 999001},
                {"context": "legacy/trunk-status", "integration_id": None},
            ),
            "feat%2Fpr1": [],
        },
    )
    _wire_cli_forge(monkeypatch, SubprocessGh(run=fake_gh, repo="e0da/tau"))
    with pytest.raises(SystemExit) as exc_info:
        main(["pr", "ready", "2", "--repo", "e0da/tau"])
    assert exc_info.value.code == 1
    assert fake_gh.marked_ready == []
    err = capsys.readouterr().err
    assert "legacy/trunk-status" in err
    assert "not observed" in err


def test_pinned_integration_id_attribution_passes_matching_app_and_refuses_spoof_or_missing_app(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Pinned integration_id passes matching appId; spoofing or missing app fails closed."""
    rules = {
        "main": _required_status_rule(
            {"context": "ci / tau CI", "integration_id": 15368},
            {"context": "tau / review", "integration_id": 999001},
        )
    }

    # (a) Matching app.id -> PASSES
    matching_fake = LeastPrivFakeGh(
        check_runs=[
            _actions_check_run("ci / tau CI"),
            _review_app_check_run("tau / review"),
        ],
        is_draft=True,
        review_decision="REVIEW_REQUIRED",
        merge_state_status="BLOCKED",
        branch_rules=rules,
    )
    _wire_cli_forge(monkeypatch, SubprocessGh(run=matching_fake, repo="e0da/tau"))
    with pytest.raises(SystemExit) as exc_match:
        main(["pr", "ready", "42", "--repo", "e0da/tau"])
    assert exc_match.value.code == 0
    assert matching_fake.marked_ready == [42]

    # (b1) Different non-review GitHub App spoofing the same check name -> REFUSED
    spoof_app_run = {
        **_review_app_check_run("tau / review"),
        "app": {"id": 777777, "slug": "other-bot", "name": "Other Bot"},
    }
    spoof_fake = LeastPrivFakeGh(
        check_runs=[
            _actions_check_run("ci / tau CI"),
            spoof_app_run,
        ],
        is_draft=True,
        review_decision="REVIEW_REQUIRED",
        merge_state_status="BLOCKED",
        branch_rules=rules,
    )
    _wire_cli_forge(monkeypatch, SubprocessGh(run=spoof_fake, repo="e0da/tau"))
    with pytest.raises(SystemExit) as exc_spoof:
        main(["pr", "ready", "42", "--repo", "e0da/tau"])
    assert exc_spoof.value.code == 1
    assert spoof_fake.marked_ready == []
    err_spoof = capsys.readouterr().err
    assert "999001" in err_spoof or "integration_id" in err_spoof

    # (b2) Missing app object (unattributed check run) -> REFUSED
    unattributed_run = dict(_review_app_check_run("tau / review"))
    unattributed_run.pop("app")
    unattributed_fake = LeastPrivFakeGh(
        check_runs=[
            _actions_check_run("ci / tau CI"),
            unattributed_run,
        ],
        is_draft=True,
        review_decision="REVIEW_REQUIRED",
        merge_state_status="BLOCKED",
        branch_rules=rules,
    )
    _wire_cli_forge(monkeypatch, SubprocessGh(run=unattributed_fake, repo="e0da/tau"))
    with pytest.raises(SystemExit) as exc_unattr:
        main(["pr", "ready", "42", "--repo", "e0da/tau"])
    assert exc_unattr.value.code == 1
    assert unattributed_fake.marked_ready == []
    err_unattr = capsys.readouterr().err
    assert "999001" in err_unattr or "tau / review" in err_unattr
