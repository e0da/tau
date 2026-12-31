"""Tests for ADR #772 Peel 2: review_quorum mode, tau / policy Check Run, rulesets, and CLI."""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from tau import composition
from tau.app import pr as pr_app
from tau.app.pr import review as pr_review
from tau.app.repo import sync as repo_ruleset_sync
from tau.contracts.ci import CheckRun
from tau.contracts.classification import LadderReport
from tau.contracts.pr import PullRequest, RequiredCheck, Review
from tau.contracts.system_model import (
    DraftToReadyPolicySpec,
    ExtractedFact,
    PrincipalSpec,
    QuorumRequirementSpec,
    ReadyToMergePolicySpec,
    ReviewGroupSpec,
    ReviewPolicySpec,
    SystemModel,
)
from tau.domain.attack_lenses import FalsificationEvidence
from tau.domain.pr_gate import (
    DEFAULT_REVIEW_POLICY_ID,
    POLICY_CHECK_NAME,
    REVIEW_CHECK_NAME,
    VALID_AUTHORITY_MODES,
    check_review_authority,
    evaluate_pr,
    evaluate_ready_guard,
    parse_principal_map,
    pr_to_review_snapshot,
)
from tau.domain.ruleset import (
    build_protect_main_ruleset,
    diff_ruleset,
    merge_ruleset,
    validate_ruleset_invariants,
)
from tau.domain.verdict_record import (
    VERDICT_RECORD_VERSION,
    Axis12Check,
    ModelEvidenceChecklist,
    VerdictRecord,
    pr_body_digest,
    render_verdict_record_block,
)
from tau.entrypoints.cli import main as cli_main
from tau.testing.fakes.git import FakeGit

HEAD_SHA = "a" * 40
OLD_SHA = "b" * 40

_VALID_PR_BODY = (
    "As a **maintainer**, I can **enforce declarative review quorums**, "
    "so that **tier-1 and tier-2 reviews stay fail-closed**.\n\n"
    "## Verification\n- pytest\n\n"
    "## Defenses\n- Model 0026\n\n"
    "## Principles Cited\n- Prove It Works\n"
)

_PRINCIPALS: dict[str, PrincipalSpec] = {
    "principal.integrator_app": PrincipalSpec(
        id="principal.integrator_app",
        kind="github_app",
        trust_boundary="boundary.primary",
        capabilities=("open_pr", "push_branch", "arm_auto_merge", "read_repo"),
        description="Integrator app",
    ),
    "principal.reviewer_app": PrincipalSpec(
        id="principal.reviewer_app",
        kind="github_app",
        trust_boundary="boundary.primary",
        capabilities=("post_pr_review", "post_review_check", "read_repo"),
        description="Reviewer app",
    ),
    "principal.human_sovereign": PrincipalSpec(
        id="principal.human_sovereign",
        kind="human_sovereign",
        trust_boundary="boundary.primary",
        capabilities=("open_pr", "push_branch", "approve_pr", "bypass_protect_main", "read_repo"),
        description="Human sovereign",
    ),
}

_GROUPS: dict[str, ReviewGroupSpec] = {
    "group.tier_1": ReviewGroupSpec(
        id="group.tier_1",
        description="Tier 1 automated review",
        trust_boundary="boundary.primary",
        member_kind="github_app",
        members=("principal.reviewer_app",),
    ),
    "group.tier_2": ReviewGroupSpec(
        id="group.tier_2",
        description="Tier 2 human approval",
        trust_boundary="boundary.primary",
        member_kind="human_sovereign",
        members=("principal.human_sovereign",),
    ),
}

_POLICY = ReviewPolicySpec(
    id=DEFAULT_REVIEW_POLICY_ID,
    description="Default two-tier managed policy",
    trust_boundary="boundary.primary",
    draft_to_ready=DraftToReadyPolicySpec(
        quorums=(QuorumRequirementSpec(group="group.tier_1", min_approvals=1),),
        require_ci_green=True,
        require_zero_unresolved_threads=True,
        require_zero_changes_requested=True,
        require_zero_unresolved_decisions=True,
    ),
    ready_to_merge=ReadyToMergePolicySpec(
        require_draft_to_ready=True,
        quorums=(QuorumRequirementSpec(group="group.tier_2", min_approvals=1),),
        stacked_merge_method="merge",
        standalone_merge_method="squash",
    ),
)

_PRINCIPAL_MAP: dict[str, str] = {
    "e0da-tau[bot]": "principal.integrator_app",
    "e0da-review[bot]": "principal.reviewer_app",
    "maintainer": "principal.human_sovereign",
}


def _verdict_body(
    pr_number: int,
    *,
    head_sha: str = HEAD_SHA,
    body: str = _VALID_PR_BODY,
    reviewer: str = "e0da-review[bot]",
) -> str:
    return render_verdict_record_block(
        VerdictRecord(
            schema_version=VERDICT_RECORD_VERSION,
            pr_number=pr_number,
            head_sha=head_sha,
            reviewer=reviewer,
            reviewer_harness="cold-review",
            verdict="APPROVE",
            pr_body_sha256=pr_body_digest(body),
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


def _review(
    login: str,
    state: str,
    *,
    commit: str = HEAD_SHA,
    submitted_at: str = "2026-12-26T10:00:00Z",
    body: str = "",
) -> dict[str, object]:
    payload: dict[str, object] = {
        "author": {"login": login},
        "state": state,
        "submittedAt": submitted_at,
        "commit": {"oid": commit},
    }
    if body:
        payload["body"] = body
    return payload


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
        "startedAt": "2026-12-26T10:00:00Z",
    }


class _FakeForge:
    def __init__(
        self,
        pr: PullRequest | None = None,
        *,
        slug: str = "e0da/tau",
        error: Exception | None = None,
        required_check_specs: Mapping[str, tuple[RequiredCheck, ...]] | None = None,
    ) -> None:
        self._pr = pr
        self._slug = slug
        self._error = error
        self._required_check_specs = dict(required_check_specs or {})
        self.marked_ready: list[int] = []
        self.merged: list[tuple[int, str]] = []

    def branch_required_check_specs(self, branch: str) -> tuple[RequiredCheck, ...]:
        return self._required_check_specs.get(branch, ())

    def repo_slug(self) -> str:
        return self._slug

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
        self.marked_ready.append(pr_number)
        return 0

    def merge_pr(self, pr_number: int, *, head_sha: str) -> int:
        self.merged.append((pr_number, head_sha))
        return 0


class _FakeSystemModelPort:
    def __init__(self, model: SystemModel | None = None, *, error: Exception | None = None) -> None:
        self._model = model or SystemModel(
            principals=_PRINCIPALS,
            review_groups=_GROUPS,
            review_policies={DEFAULT_REVIEW_POLICY_ID: _POLICY},
        )
        self._error = error

    def load_model(self, repo_root: Path | None = None) -> SystemModel:
        _ = repo_root
        if self._error is not None:
            raise self._error
        return self._model

    def extract_facts(
        self,
        model: SystemModel,
        repo_root: Path | None = None,
    ) -> tuple[ExtractedFact, ...]:
        _ = (model, repo_root)
        return ()


class _FakeChecks:
    def __init__(self, rc: int = 0) -> None:
        self.rc = rc
        self.calls: list[dict[str, Any]] = []

    def create(self, repo: str, *, token: str, fields: dict[str, str]) -> int:
        self.calls.append({"repo": repo, "token": token, "fields": dict(fields)})
        return self.rc

    def runs(
        self, repo: str, *, ref: str, name: str, token: str, since: datetime
    ) -> list[CheckRun]:
        _ = (repo, ref, name, token, since)
        return []


class _FakePoster:
    def __init__(self, rc: int = 0) -> None:
        self.rc = rc
        self.calls: list[dict[str, Any]] = []

    def create(
        self,
        repo: str,
        pr_number: int,
        *,
        token: str,
        commit_id: str,
        event: str,
        body: str,
    ) -> int:
        self.calls.append(
            {
                "repo": repo,
                "pr_number": pr_number,
                "token": token,
                "commit_id": commit_id,
                "event": event,
                "body": body,
            }
        )
        return self.rc


class _FakeRulesets:
    def __init__(self, existing: list[dict[str, Any]] | None = None) -> None:
        self._existing = existing or []
        self.created: list[dict[str, Any]] = []
        self.updated: list[tuple[int, dict[str, Any]]] = []

    def list_rulesets(self, repo: str) -> list[dict[str, Any]]:
        _ = repo
        return list(self._existing)

    def get_ruleset(self, repo: str, ruleset_id: int) -> dict[str, Any]:
        _ = repo
        for item in self._existing:
            if item.get("id") == ruleset_id:
                return dict(item)
        raise KeyError(ruleset_id)

    def create_ruleset(self, repo: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        _ = repo
        rec = dict(payload, id=99)
        self.created.append(rec)
        return rec

    def update_ruleset(
        self, repo: str, ruleset_id: int, payload: Mapping[str, Any]
    ) -> dict[str, Any]:
        _ = repo
        rec = dict(payload, id=ruleset_id)
        self.updated.append((ruleset_id, rec))
        return rec


# ---------------------------------------------------------------------------
# 1. Domain: authority modes, parse_principal_map, and pr_to_review_snapshot
# ---------------------------------------------------------------------------


def test_review_quorum_authority_mode_and_check_review_authority() -> None:
    assert "review_quorum" in VALID_AUTHORITY_MODES
    assert POLICY_CHECK_NAME == "tau / policy"

    for event in ("APPROVE", "REQUEST_CHANGES", "COMMENT"):
        for as_check_run in (False, True):
            assert (
                check_review_authority(
                    event=event,
                    authority_mode="review_quorum",
                    as_check_run=as_check_run,
                )
                is None
            )

    # Backward compatibility: three_principal still blocks native APPROVE
    err = check_review_authority(
        event="APPROVE", authority_mode="three_principal", as_check_run=False
    )
    assert err is not None and "inv_human_sovereignty" in err


def test_parse_principal_map_valid_and_invalid() -> None:
    assert parse_principal_map(None) == {}
    assert parse_principal_map([]) == {}
    assert parse_principal_map(
        ["alice = principal.human_sovereign", "bot=principal.reviewer_app"]
    ) == {
        "alice": "principal.human_sovereign",
        "bot": "principal.reviewer_app",
    }
    for bad in ("no-equals", "=principal.x", "alice=", "  =  "):
        with pytest.raises(ValueError, match="Invalid principal mapping"):
            parse_principal_map([bad])


def test_pr_to_review_snapshot_bridges_status_reviews_principals_and_ci() -> None:
    pr = PullRequest(
        author_login="e0da-tau[bot]",
        base_ref_name="feat/parent",
        head_ref_oid=HEAD_SHA,
        is_draft=True,
        state="OPEN",
        unresolved_threads=0,
        files=({"path": "py/tau/domain/pr_gate.py"},),
        reviews=(
            _review("e0da-review[bot]", "COMMENTED", submitted_at="2026-12-26T09:00:00Z"),
            _review("e0da-review[bot]", "DISMISSED", submitted_at="2026-12-26T09:30:00Z"),
            _review("maintainer", "APPROVED", submitted_at="2026-12-26T10:05:00Z"),
            _review("e0da-review[bot]", "APPROVED", submitted_at="2026-12-26T10:00:00Z"),
            _review("unmapped-user", "CHANGES_REQUESTED", submitted_at="2026-12-26T10:00:00Z"),
            {"author": {}, "state": "APPROVED", "submittedAt": "2026-12-26T10:01:00Z"},
        ),
        status_check_rollup=(
            _check_run("ci / tau CI", status="COMPLETED", conclusion="SUCCESS"),
            # Self-referential checks in failure/in-progress must be excluded from ci_green
            _check_run(POLICY_CHECK_NAME, status="COMPLETED", conclusion="FAILURE", workflow=""),
            _check_run("pr-ready-guard", status="IN_PROGRESS", conclusion="", workflow="CI"),
            _check_run(REVIEW_CHECK_NAME, status="COMPLETED", conclusion="FAILURE", workflow=""),
        ),
    )

    snap = pr_to_review_snapshot(
        pr,
        principal_map=_PRINCIPAL_MAP,
        same_change_heads=frozenset({OLD_SHA}),
        unresolved_decisions=2,
        merge_method="merge",
        head_order={OLD_SHA: 1, HEAD_SHA: 2},
    )

    assert snap.status == "draft"
    assert snap.author == "principal.integrator_app"
    assert snap.head_id == HEAD_SHA
    assert snap.ci_green is True
    assert snap.open_threads == 0
    assert snap.unresolved_decisions == 2
    assert snap.changed_files == ("py/tau/domain/pr_gate.py",)
    assert snap.same_change_heads == frozenset({OLD_SHA})
    assert snap.stacked is True
    assert snap.merge_method == "merge"
    assert snap.head_order == {OLD_SHA: 1, HEAD_SHA: 2}
    # Ordered by submittedAt, tie-breaking APPROVED before CHANGES_REQUESTED, monotonic seq
    assert [(r.seq, r.principal_id, r.verdict) for r in snap.reviews] == [
        (1, "principal.reviewer_app", "APPROVED"),
        (2, "unmapped-user", "CHANGES_REQUESTED"),
        (3, "principal.human_sovereign", "APPROVED"),
    ]


def test_pr_to_review_snapshot_merged_status_and_ci_edge_cases() -> None:
    merged_pr = PullRequest(
        author_login="alice",
        base_ref_name="main",
        head_ref_oid=HEAD_SHA,
        is_draft=False,
        state="MERGED",
        unresolved_threads=None,
        status_check_rollup=(),
    )
    snap = pr_to_review_snapshot(merged_pr, changed_files=("README.md",))
    assert snap.status == "merged"
    assert snap.author == "alice"
    assert snap.stacked is False
    assert snap.open_threads == -1  # fail closed on unknown unresolved_threads
    assert snap.ci_green is False  # no CI checks reported -> not green
    assert snap.changed_files == ("README.md",)

    # ignore_in_progress=True allows in-progress sibling CI, still fails on completed failure
    in_progress_pr = PullRequest(
        author_login="alice",
        base_ref_name="main",
        head_ref_oid=HEAD_SHA,
        is_draft=False,
        status_check_rollup=(
            _check_run("ci / tau CI", status="IN_PROGRESS", conclusion=""),
            {"context": "external/status", "state": "PENDING"},
        ),
    )
    assert pr_to_review_snapshot(in_progress_pr, ignore_in_progress=False).ci_green is False
    assert pr_to_review_snapshot(in_progress_pr, ignore_in_progress=True).ci_green is True

    failed_pr = PullRequest(
        author_login="alice",
        base_ref_name="main",
        head_ref_oid=HEAD_SHA,
        is_draft=False,
        status_check_rollup=(_check_run("ci / tau CI", status="COMPLETED", conclusion="FAILURE"),),
    )
    assert pr_to_review_snapshot(failed_pr, ignore_in_progress=True).ci_green is False

    failed_status_ctx_pr = PullRequest(
        author_login="alice",
        base_ref_name="main",
        head_ref_oid=HEAD_SHA,
        is_draft=False,
        status_check_rollup=({"context": "legacy/ci", "state": "FAILURE"},),
    )
    assert pr_to_review_snapshot(failed_status_ctx_pr, ignore_in_progress=True).ci_green is False

    skipped_only_pr = PullRequest(
        author_login="alice",
        base_ref_name="main",
        head_ref_oid=HEAD_SHA,
        is_draft=False,
        status_check_rollup=(_check_run("ci / tau CI", status="COMPLETED", conclusion="SKIPPED"),),
    )
    assert pr_to_review_snapshot(skipped_only_pr, ignore_in_progress=False).ci_green is False


# ---------------------------------------------------------------------------
# 2. Domain: evaluate_ready_guard and evaluate_pr in review_quorum mode
# ---------------------------------------------------------------------------


def test_evaluate_ready_guard_review_quorum_mode() -> None:
    # Draft PR passes immediately
    draft = PullRequest(author_login="e0da-tau[bot]", head_ref_oid=HEAD_SHA, is_draft=True)
    assert evaluate_ready_guard(draft, authority_mode="review_quorum") == []

    # Fail closed when policy or groups missing
    non_draft = PullRequest(
        author_login="e0da-tau[bot]",
        base_ref_name="main",
        head_ref_oid=HEAD_SHA,
        is_draft=False,
        unresolved_threads=0,
    )
    missing_err = evaluate_ready_guard(non_draft, authority_mode="review_quorum")
    assert any("review_policy and review_groups are required" in err for err in missing_err)

    # Non-draft lacking tier_1 approval fails with ready-guard guidance
    unapproved = PullRequest(
        author_login="e0da-tau[bot]",
        base_ref_name="main",
        head_ref_oid=HEAD_SHA,
        is_draft=False,
        unresolved_threads=0,
        status_check_rollup=(_check_run("ci / tau CI", status="IN_PROGRESS", conclusion=""),),
    )
    errs = evaluate_ready_guard(
        unapproved,
        authority_mode="review_quorum",
        review_policy=_POLICY,
        review_groups=_GROUPS,
        principals=_PRINCIPALS,
        principal_map=_PRINCIPAL_MAP,
    )
    assert any("group.tier_1" in err for err in errs)
    assert any("gh pr ready --undo" in err for err in errs)

    # Non-draft with tier_1 approval and in-progress sibling CI passes
    approved = PullRequest(
        author_login="e0da-tau[bot]",
        base_ref_name="main",
        head_ref_oid=HEAD_SHA,
        is_draft=False,
        unresolved_threads=0,
        reviews=(_review("e0da-review[bot]", "APPROVED"),),
        status_check_rollup=(
            _check_run("ci / tau CI", status="IN_PROGRESS", conclusion=""),
            _check_run("pr-ready-guard", status="IN_PROGRESS", conclusion=""),
        ),
    )
    assert (
        evaluate_ready_guard(
            approved,
            authority_mode="review_quorum",
            review_policy=_POLICY,
            review_groups=_GROUPS,
            principals=_PRINCIPALS,
            principal_map=_PRINCIPAL_MAP,
        )
        == []
    )


def test_evaluate_pr_review_quorum_draft_to_ready_and_ready_to_merge() -> None:
    base_kwargs: dict[str, Any] = {
        "author_login": "e0da-tau[bot]",
        "base_ref_name": "main",
        "head_ref_oid": HEAD_SHA,
        "unresolved_threads": 0,
        "body": _VALID_PR_BODY,
        "status_check_rollup": (
            _check_run("ci / tau CI", status="COMPLETED", conclusion="SUCCESS"),
            _check_run(POLICY_CHECK_NAME, status="IN_PROGRESS", conclusion="", workflow=""),
        ),
    }

    # Missing policy/groups fails closed
    pr_tier1_only = PullRequest(
        **base_kwargs,
        is_draft=True,
        reviews=(_review("e0da-review[bot]", "APPROVED"),),
    )
    assert any(
        "review_policy and review_groups are required" in err
        for err in evaluate_pr(pr_tier1_only, allow_draft=True, authority_mode="review_quorum")
    )

    # Draft-to-Ready (allow_draft=True) passes with tier_1 approval + green CI
    assert (
        evaluate_pr(
            pr_tier1_only,
            allow_draft=True,
            authority_mode="review_quorum",
            review_policy=_POLICY,
            review_groups=_GROUPS,
            principals=_PRINCIPALS,
            principal_map=_PRINCIPAL_MAP,
        )
        == []
    )

    # Ready-to-Merge (allow_draft=False) fails if still draft or missing tier_2 human approval
    pr_ready_tier1_only = PullRequest(
        **base_kwargs,
        is_draft=False,
        reviews=(_review("e0da-review[bot]", "APPROVED"),),
    )
    merge_errs = evaluate_pr(
        pr_ready_tier1_only,
        allow_draft=False,
        authority_mode="review_quorum",
        review_policy=_POLICY,
        review_groups=_GROUPS,
        principals=_PRINCIPALS,
        principal_map=_PRINCIPAL_MAP,
    )
    assert any("group.tier_2" in err for err in merge_errs)

    # Ready-to-Merge passes when both tier_1 and tier_2 approve on head + valid body + fresh ladder
    pr_both = PullRequest(
        **base_kwargs,
        is_draft=False,
        reviews=(
            _review("e0da-review[bot]", "APPROVED", submitted_at="2026-12-26T10:00:00Z"),
            _review("maintainer", "APPROVED", submitted_at="2026-12-26T10:05:00Z"),
        ),
    )
    assert (
        evaluate_pr(
            pr_both,
            allow_draft=False,
            authority_mode="review_quorum",
            review_policy=_POLICY,
            review_groups=_GROUPS,
            principals=_PRINCIPALS,
            principal_map=_PRINCIPAL_MAP,
            merge_method="squash",
        )
        == []
    )

    # Stale ladder report still blocks in review_quorum mode
    stale_ladder = LadderReport(
        head_sha=OLD_SHA,
        passed=True,
        blocked=False,
        required_rung_unavailable=False,
        rungs=(),
    )
    ladder_errs = evaluate_pr(
        pr_both,
        allow_draft=False,
        authority_mode="review_quorum",
        review_policy=_POLICY,
        review_groups=_GROUPS,
        principals=_PRINCIPALS,
        principal_map=_PRINCIPAL_MAP,
        ladder_report=stale_ladder,
    )
    assert ladder_errs


# ---------------------------------------------------------------------------
# 3. Domain: Ruleset builder, invariants, and merge in review_quorum mode
# ---------------------------------------------------------------------------


def test_ruleset_review_quorum_build_validate_and_merge() -> None:
    # Default three_principal unchanged
    tp = build_protect_main_ruleset(review_app_id=424242)
    assert validate_ruleset_invariants(tp) == []
    tp_pr_rule = next(r for r in tp["rules"] if r["type"] == "pull_request")
    assert tp_pr_rule["parameters"]["required_approving_review_count"] == 1
    tp_chk_rule = next(r for r in tp["rules"] if r["type"] == "required_status_checks")
    assert {"context": REVIEW_CHECK_NAME, "integration_id": 424242} in tp_chk_rule["parameters"][
        "required_status_checks"
    ]

    # review_quorum builds count>=2 and pins tau / policy
    rq = build_protect_main_ruleset(review_app_id=424242, authority_mode="review_quorum")
    assert validate_ruleset_invariants(rq, authority_mode="review_quorum") == []
    rq_pr_rule = next(r for r in rq["rules"] if r["type"] == "pull_request")
    assert rq_pr_rule["parameters"]["required_approving_review_count"] == 2
    assert rq_pr_rule["parameters"]["dismiss_stale_reviews_on_push"] is True
    assert rq_pr_rule["parameters"]["required_review_thread_resolution"] is True
    rq_chk_rule = next(r for r in rq["rules"] if r["type"] == "required_status_checks")
    assert rq_chk_rule["parameters"]["required_status_checks"] == [
        {"context": "ci / tau CI"},
        {"context": POLICY_CHECK_NAME, "integration_id": 424242},
    ]

    # Custom required_approvals=3 allowed; <2 rejected in review_quorum
    rq3 = build_protect_main_ruleset(
        review_app_id=424242, authority_mode="review_quorum", required_approvals=3
    )
    assert (
        validate_ruleset_invariants(rq3, authority_mode="review_quorum", required_approvals=3) == []
    )
    for bad_count in (0, 1):
        with pytest.raises(ValueError, match="required_approvals >= 2"):
            build_protect_main_ruleset(
                review_app_id=424242,
                authority_mode="review_quorum",
                required_approvals=bad_count,
            )
    with pytest.raises(ValueError, match="required_approvals must be >= 1"):
        build_protect_main_ruleset(
            review_app_id=424242, authority_mode="three_principal", required_approvals=0
        )
    with pytest.raises(ValueError, match="Unsupported ruleset authority_mode"):
        build_protect_main_ruleset(review_app_id=424242, authority_mode="legacy")

    # Validation catches three_principal ruleset evaluated under review_quorum
    errs = validate_ruleset_invariants(tp, authority_mode="review_quorum")
    assert any("required_approving_review_count must be >= 2" in e for e in errs)
    assert any(POLICY_CHECK_NAME in e for e in errs)

    # Validation catches invalid authority_mode / required_approvals
    assert validate_ruleset_invariants(rq, authority_mode="legacy")
    assert validate_ruleset_invariants(rq, authority_mode="review_quorum", required_approvals=1)

    # merge_ruleset pins tau / policy cleanly while preserving existing checks/rules
    existing = {
        "id": 77,
        "name": "protect-main",
        "target": "branch",
        "enforcement": "active",
        "bypass_actors": [],
        "conditions": {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}},
        "rules": [
            {"type": "deletion"},
            {
                "type": "pull_request",
                "parameters": {
                    "required_approving_review_count": 1,
                    "dismiss_stale_reviews_on_push": True,
                    "required_review_thread_resolution": True,
                    "require_code_owner_review": False,
                    "require_last_push_approval": False,
                },
            },
            {
                "type": "required_status_checks",
                "parameters": {
                    "strict_required_status_checks_policy": False,
                    "required_status_checks": [
                        {"context": "Analyze (python)", "integration_id": 15368},
                        {"context": POLICY_CHECK_NAME, "integration_id": 999},
                    ],
                },
            },
        ],
    }
    merged = merge_ruleset(existing, rq)
    assert validate_ruleset_invariants(merged, authority_mode="review_quorum") == []
    merged_chk = next(r for r in merged["rules"] if r["type"] == "required_status_checks")
    assert merged_chk["parameters"]["required_status_checks"] == [
        {"context": "Analyze (python)", "integration_id": 15368},
        {"context": "ci / tau CI"},
        {"context": POLICY_CHECK_NAME, "integration_id": 424242},
    ]
    assert diff_ruleset(merged, merge_ruleset(merged, rq)) == {"action": "noop", "changed_keys": []}


# ---------------------------------------------------------------------------
# 4. App, Composition, Live SystemModel & CLI Wiring
# ---------------------------------------------------------------------------


def test_app_pr_check_review_policy_live_system_model_and_post_check(
    capsys: pytest.CaptureFixture[str],
) -> None:
    live_model_port = composition.system_model()

    valid_body = (
        "As a **maintainer**, I can **enforce declarative review quorums**, "
        "so that **tier-1 and tier-2 reviews stay fail-closed**.\n\n"
        "## Verification\n- pytest\n\n"
        "## Defenses\n- none added\n\n"
        "## Principles Cited\n- Prove It Works\n"
    )
    passing_pr = PullRequest(
        author_login="e0da-tau[bot]",
        base_ref_name="main",
        head_ref_oid=HEAD_SHA,
        is_draft=False,
        unresolved_threads=0,
        body=valid_body,
        reviews=(
            _review(
                "e0da-review[bot]",
                "APPROVED",
                submitted_at="2026-12-26T10:00:00Z",
                body=_verdict_body(772, body=valid_body),
            ),
            _review("maintainer", "APPROVED", submitted_at="2026-12-26T10:05:00Z"),
        ),
        status_check_rollup=(_check_run("ci / tau CI", status="COMPLETED", conclusion="SUCCESS"),),
    )

    checks = _FakeChecks()
    rc = pr_app.check(
        772,
        review_policy=True,
        policy_id=DEFAULT_REVIEW_POLICY_ID,
        transition="ready_to_merge",
        post_check=True,
        principal_map=_PRINCIPAL_MAP,
        as_json=True,
        repo="e0da/tau",
        gh=_FakeForge(passing_pr),
        git=FakeGit(()),
        system_model=live_model_port,
        checks=checks,
        token=lambda: "ghs_review_tok",
    )
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["passed"] is True
    assert payload["transition"] == "ready_to_merge"
    assert payload["check_posted"] is True
    assert payload["check_conclusion"] == "success"
    assert len(checks.calls) == 1
    assert checks.calls[0]["repo"] == "e0da/tau"
    assert checks.calls[0]["fields"]["name"] == POLICY_CHECK_NAME
    assert checks.calls[0]["fields"]["conclusion"] == "success"
    assert checks.calls[0]["fields"]["output[summary]"] == payload["summary"]

    # Failing evaluation posts conclusion=failure and returns exit 1
    failing_pr = PullRequest(
        author_login="e0da-tau[bot]",
        base_ref_name="main",
        head_ref_oid=HEAD_SHA,
        is_draft=False,
        unresolved_threads=0,
        body=valid_body,
        reviews=(
            _review(
                "e0da-review[bot]",
                "APPROVED",
                body=_verdict_body(772, body=valid_body),
            ),
        ),
        status_check_rollup=(_check_run("ci / tau CI", status="COMPLETED", conclusion="SUCCESS"),),
    )
    fail_checks = _FakeChecks()
    fail_rc = pr_app.check(
        772,
        review_policy=True,
        transition="ready_to_merge",
        post_check=True,
        principal_map=_PRINCIPAL_MAP,
        repo="e0da/tau",
        gh=_FakeForge(failing_pr),
        git=FakeGit(()),
        system_model=live_model_port,
        checks=fail_checks,
        token=lambda: "ghs_review_tok",
    )
    assert fail_rc == 1
    out = capsys.readouterr().out
    assert "### Review Policy: `ready_to_merge` — FAIL" in out
    assert f"Posted check-run '{POLICY_CHECK_NAME}' (conclusion=failure)" in out
    assert fail_checks.calls[0]["fields"]["conclusion"] == "failure"

    # draft_to_ready passes for tier_1-only PR
    d2r_rc = pr_app.check(
        772,
        review_policy=True,
        transition="draft_to_ready",
        principal_map=_PRINCIPAL_MAP,
        gh=_FakeForge(failing_pr),
        git=FakeGit(()),
        system_model=live_model_port,
    )
    assert d2r_rc == 0
    assert "### Review Policy: `draft_to_ready` — PASS" in capsys.readouterr().out

    # Missing review App token returns exit 6 (AUTH_REQUIRED_EXIT)
    missing_tok_rc = pr_app.check(
        772,
        review_policy=True,
        transition="draft_to_ready",
        post_check=True,
        principal_map=_PRINCIPAL_MAP,
        repo="e0da/tau",
        gh=_FakeForge(failing_pr),
        git=FakeGit(()),
        system_model=live_model_port,
        checks=_FakeChecks(),
        token=lambda: None,
    )
    assert missing_tok_rc == pr_review.AUTH_REQUIRED_EXIT
    assert "review App token is unavailable" in capsys.readouterr().err


def test_app_pr_check_ready_guard_review_quorum_live_model(
    capsys: pytest.CaptureFixture[str],
) -> None:
    live_model_port = composition.system_model()

    ready_pr = PullRequest(
        author_login="e0da-tau[bot]",
        base_ref_name="main",
        head_ref_oid=HEAD_SHA,
        is_draft=False,
        unresolved_threads=0,
        reviews=(_review("e0da-review[bot]", "APPROVED", body=_verdict_body(772, body="")),),
        status_check_rollup=(_check_run("ci / tau CI", status="IN_PROGRESS", conclusion=""),),
    )
    assert (
        pr_app.check(
            772,
            ready_guard=True,
            authority_mode="review_quorum",
            principal_map=_PRINCIPAL_MAP,
            gh=_FakeForge(ready_pr),
            git=FakeGit(()),
            system_model=live_model_port,
        )
        == 0
    )

    # Missing system_model fails closed
    rc_missing = pr_app.check(
        772,
        ready_guard=True,
        authority_mode="review_quorum",
        gh=_FakeForge(ready_pr),
        git=FakeGit(()),
    )
    assert rc_missing == 1
    assert "system_model port is required" in capsys.readouterr().err


def test_cli_pr_check_review_policy_and_ready_guard_wiring(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, object]] = []
    fake_model = _FakeSystemModelPort()
    fake_checks = _FakeChecks()
    fake_ports = pr_review.ReviewPorts(
        reviews=_FakePoster(),
        token=lambda: "tok",
        checks=fake_checks,
    )

    def _fake_pr_check(pr_number: int | None = None, **kwargs: object) -> int:
        calls.append({"pr_number": pr_number, **kwargs})
        return 0

    monkeypatch.setattr("tau.composition.actions.pr_check", _fake_pr_check)
    monkeypatch.setattr(composition, "system_model", lambda: fake_model)

    def _fake_ports(*, repo: str | None = None) -> pr_review.ReviewPorts:
        _ = repo
        return fake_ports

    monkeypatch.setattr(composition, "pr_review_ports", _fake_ports)

    with pytest.raises(SystemExit) as exc:
        cli_main(
            [
                "pr",
                "check",
                "772",
                "--review-policy",
                "--policy-id",
                DEFAULT_REVIEW_POLICY_ID,
                "--transition",
                "draft_to_ready",
                "--post-check",
                "--principal-map",
                "e0da-review[bot]=principal.reviewer_app",
                "--principal-map",
                "maintainer=principal.human_sovereign",
                "--repo",
                "e0da/tau",
                "--json",
            ]
        )
    assert exc.value.code == 0
    assert len(calls) == 1
    assert calls[0]["pr_number"] == 772
    assert calls[0]["review_policy"] is True
    assert calls[0]["policy_id"] == DEFAULT_REVIEW_POLICY_ID
    assert calls[0]["transition"] == "draft_to_ready"
    assert calls[0]["post_check"] is True
    assert calls[0]["as_json"] is True
    assert calls[0]["principal_map"] == {
        "e0da-review[bot]": "principal.reviewer_app",
        "maintainer": "principal.human_sovereign",
    }
    assert calls[0]["system_model"] is fake_model
    assert calls[0]["checks"] is fake_checks
    assert calls[0]["token"] is fake_ports.token

    # ready-guard with review_quorum loads system_model
    calls.clear()
    with pytest.raises(SystemExit) as rg_exc:
        cli_main(
            [
                "pr",
                "check",
                "772",
                "--ready-guard",
                "--authority-mode",
                "review_quorum",
                "--principal-map",
                "e0da-review[bot]=principal.reviewer_app",
                "--repo",
                "e0da/tau",
            ]
        )
    assert rg_exc.value.code == 0
    assert calls[0]["authority_mode"] == "review_quorum"
    assert calls[0]["system_model"] is fake_model
    assert calls[0]["principal_map"] == {"e0da-review[bot]": "principal.reviewer_app"}


def test_cli_pr_check_review_policy_flag_errors(capsys: pytest.CaptureFixture[str]) -> None:
    bad_invocations = [
        ["pr", "check", "--review-policy"],
        ["pr", "check", "10", "--post-check"],
        ["pr", "check", "10", "--transition", "draft_to_ready"],
        ["pr", "check", "10", "--policy-id", "review_policy.default_managed"],
        ["pr", "check", "10", "--principal-map", "a=b"],
        ["pr", "check", "10", "--review-policy", "--ready-guard"],
        ["pr", "check", "10", "--review-policy", "--principal-map", "bad-mapping"],
    ]
    for argv in bad_invocations:
        with pytest.raises(SystemExit) as exc:
            cli_main(argv)
        assert exc.value.code == 2, f"expected exit 2 for {argv}, got {exc.value.code}"
        assert "error:" in capsys.readouterr().err


def test_cli_pr_review_create_and_repo_sync_review_quorum(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    poster = _FakePoster()
    checks = _FakeChecks()

    def _fake_ports(*, repo: str | None = None) -> pr_review.ReviewPorts:
        _ = repo
        return pr_review.ReviewPorts(reviews=poster, token=lambda: "ghs_tok", checks=checks)

    def _fake_forge(*, repo: str | None = None, authority_mode: str | None = None) -> _FakeForge:
        _ = (repo, authority_mode)
        return _FakeForge(
            PullRequest(author_login="e0da-tau[bot]", head_ref_oid=HEAD_SHA, body="", files=())
        )

    monkeypatch.setattr(composition, "pr_review_ports", _fake_ports)
    monkeypatch.setattr(composition, "pr_forge", _fake_forge)

    # Native APPROVE allowed in review_quorum mode (with valid structured verdict record)
    valid_record = "Reviewer: e0da-review[bot]\n\n" + render_verdict_record_block(
        VerdictRecord(
            schema_version=VERDICT_RECORD_VERSION,
            pr_number=772,
            head_sha=HEAD_SHA,
            reviewer="e0da-review[bot]",
            reviewer_harness="gemini",
            verdict="APPROVE",
            pr_body_sha256=pr_body_digest(""),
            axis_1_2=Axis12Check(checked=True, summary="Tier-1 review passed."),
            model_evidence_checklist=ModelEvidenceChecklist(True, True, True),
            axis_3_falsification=FalsificationEvidence(verdict="pass"),
            unresolved_blockers=0,
        )
    )
    with pytest.raises(SystemExit) as rev_exc:
        cli_main(
            [
                "pr",
                "review",
                "create",
                "--repo",
                "e0da/tau",
                "--pr",
                "772",
                "--commit-id",
                HEAD_SHA,
                "--event",
                "APPROVE",
                "--body",
                valid_record,
                "--authority-mode",
                "review_quorum",
            ]
        )
    assert rev_exc.value.code == 0
    assert len(poster.calls) == 1
    assert poster.calls[0]["event"] == "APPROVE"
    capsys.readouterr()

    # tau repo sync --authority-mode review_quorum
    fake_rulesets = _FakeRulesets()
    monkeypatch.setattr(composition, "rulesets", lambda: fake_rulesets)
    with pytest.raises(SystemExit) as sync_exc:
        cli_main(
            [
                "repo",
                "sync",
                "--repo",
                "e0da/tau",
                "--review-app-id",
                "424242",
                "--authority-mode",
                "review_quorum",
                "--apply",
                "--json",
            ]
        )
    assert sync_exc.value.code == 0
    sync_out = json.loads(capsys.readouterr().out)
    assert sync_out["action"] == "create"
    assert sync_out["applied"] is True
    created = fake_rulesets.created[0]
    pr_rule = next(r for r in created["rules"] if r["type"] == "pull_request")
    chk_rule = next(r for r in created["rules"] if r["type"] == "required_status_checks")
    assert pr_rule["parameters"]["required_approving_review_count"] == 2
    assert chk_rule["parameters"]["required_status_checks"] == [
        {"context": "ci / tau CI"},
        {"context": POLICY_CHECK_NAME, "integration_id": 424242},
    ]

    # repo_ruleset_sync default remains three_principal (100% backward compatible)
    fake_default = _FakeRulesets()
    res = repo_ruleset_sync("e0da/tau", review_app_id=424242, apply=True, rulesets=fake_default)
    assert res["applied"] is True
    default_pr = next(r for r in fake_default.created[0]["rules"] if r["type"] == "pull_request")
    assert default_pr["parameters"]["required_approving_review_count"] == 1


def test_app_pr_check_review_policy_error_paths(capsys: pytest.CaptureFixture[str]) -> None:
    model_port = _FakeSystemModelPort()
    pr = PullRequest(
        author_login="e0da-tau[bot]",
        base_ref_name="main",
        head_ref_oid=HEAD_SHA,
        is_draft=False,
        unresolved_threads=0,
        reviews=(_review("e0da-review[bot]", "APPROVED"),),
        status_check_rollup=(_check_run("ci / tau CI", status="COMPLETED", conclusion="SUCCESS"),),
    )

    # Unknown policy ID
    rc_unknown = pr_app.check(
        772,
        review_policy=True,
        policy_id="review_policy.missing",
        gh=_FakeForge(pr),
        git=FakeGit(()),
        system_model=model_port,
    )
    assert rc_unknown == 1
    assert "unknown review policy" in capsys.readouterr().err

    # Forge failure
    rc_forge = pr_app.check(
        772,
        review_policy=True,
        gh=_FakeForge(error=RuntimeError("gh down")),
        git=FakeGit(()),
        system_model=model_port,
    )
    assert rc_forge == 1
    assert "failed to inspect PR state" in capsys.readouterr().err

    # System model load failure
    rc_model = pr_app.check(
        772,
        review_policy=True,
        gh=_FakeForge(pr),
        git=FakeGit(()),
        system_model=_FakeSystemModelPort(error=RuntimeError("cue failed")),
    )
    assert rc_model == 1
    assert "failed to load system model" in capsys.readouterr().err

    # --post-check missing CheckRuns port
    rc_no_checks = pr_app.check(
        772,
        review_policy=True,
        transition="draft_to_ready",
        post_check=True,
        principal_map=_PRINCIPAL_MAP,
        repo="e0da/tau",
        gh=_FakeForge(pr),
        git=FakeGit(()),
        system_model=model_port,
        checks=None,
        token=lambda: "tok",
    )
    assert rc_no_checks == 1
    assert "CheckRuns port is not configured" in capsys.readouterr().err

    # --post-check missing repo slug
    rc_no_repo = pr_app.check(
        772,
        review_policy=True,
        transition="draft_to_ready",
        post_check=True,
        principal_map=_PRINCIPAL_MAP,
        gh=_FakeForge(pr, slug=""),
        git=FakeGit(()),
        system_model=model_port,
        checks=_FakeChecks(),
        token=lambda: "tok",
    )
    assert rc_no_repo == 1
    assert "repository slug is required" in capsys.readouterr().err

    # --post-check missing head SHA
    no_head_pr = PullRequest(
        author_login="e0da-tau[bot]",
        base_ref_name="main",
        head_ref_oid="",
        is_draft=False,
    )
    rc_no_head = pr_app.check(
        772,
        review_policy=True,
        transition="draft_to_ready",
        post_check=True,
        repo="e0da/tau",
        gh=_FakeForge(no_head_pr),
        git=FakeGit(()),
        system_model=model_port,
        checks=_FakeChecks(),
        token=lambda: "tok",
    )
    assert rc_no_head == 1
    assert "head SHA is missing" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# 5. Cold Red-Team Pass 1 Fixup Regressions (#779)
# ---------------------------------------------------------------------------


def test_ruleset_merge_prunes_stale_pinned_check_during_mode_migration() -> None:
    unmanaged_rules: list[dict[str, Any]] = [
        {"type": "deletion"},
        {"type": "non_fast_forward"},
        {
            "type": "code_scanning",
            "parameters": {
                "code_scanning_tools": [
                    {
                        "alerts_threshold": "errors",
                        "security_alerts_threshold": "high_or_higher",
                        "tool": "CodeQL",
                    }
                ]
            },
        },
    ]

    # three_principal -> review_quorum: prunes stale `tau / review`, pins `tau / policy`
    tp_base = build_protect_main_ruleset(review_app_id=111111, authority_mode="three_principal")
    tp_existing = {
        **tp_base,
        "id": 91,
        "rules": [
            *unmanaged_rules,
            next(r for r in tp_base["rules"] if r["type"] == "pull_request"),
            {
                "type": "required_status_checks",
                "parameters": {
                    "strict_required_status_checks_policy": False,
                    "required_status_checks": [
                        {"context": "Analyze (python)", "integration_id": 15368},
                        {"context": "ci / tau CI"},
                        {"context": REVIEW_CHECK_NAME, "integration_id": 111111},
                    ],
                },
            },
        ],
    }
    rq_desired = build_protect_main_ruleset(review_app_id=424242, authority_mode="review_quorum")
    migrated_to_rq = merge_ruleset(tp_existing, rq_desired)
    assert validate_ruleset_invariants(migrated_to_rq, authority_mode="review_quorum") == []
    rq_rule_types = [r["type"] for r in migrated_to_rq["rules"]]
    assert {"deletion", "non_fast_forward", "code_scanning"}.issubset(set(rq_rule_types))
    rq_chk = next(r for r in migrated_to_rq["rules"] if r["type"] == "required_status_checks")
    assert rq_chk["parameters"]["required_status_checks"] == [
        {"context": "Analyze (python)", "integration_id": 15368},
        {"context": "ci / tau CI"},
        {"context": POLICY_CHECK_NAME, "integration_id": 424242},
    ]
    assert all(
        c["context"] != REVIEW_CHECK_NAME for c in rq_chk["parameters"]["required_status_checks"]
    )

    # review_quorum -> three_principal: prunes stale `tau / policy`, pins `tau / review`
    tp_desired = build_protect_main_ruleset(review_app_id=777777, authority_mode="three_principal")
    migrated_to_tp = merge_ruleset(migrated_to_rq, tp_desired)
    assert validate_ruleset_invariants(migrated_to_tp, authority_mode="three_principal") == []
    tp_rule_types = [r["type"] for r in migrated_to_tp["rules"]]
    assert {"deletion", "non_fast_forward", "code_scanning"}.issubset(set(tp_rule_types))
    tp_chk = next(r for r in migrated_to_tp["rules"] if r["type"] == "required_status_checks")
    assert tp_chk["parameters"]["required_status_checks"] == [
        {"context": "Analyze (python)", "integration_id": 15368},
        {"context": "ci / tau CI"},
        {"context": REVIEW_CHECK_NAME, "integration_id": 777777},
    ]
    assert all(
        c["context"] != POLICY_CHECK_NAME for c in tp_chk["parameters"]["required_status_checks"]
    )


def test_pr_to_review_snapshot_blocks_spoofed_checks_all_skipped_and_closed_state() -> None:
    passing_ci = _check_run("ci / tau CI", status="COMPLETED", conclusion="SUCCESS", workflow="CI")

    # Spoofed workflow CheckRuns and StatusContexts named after self-referential checks fail closed
    spoof_cases: list[dict[str, object]] = [
        _check_run(POLICY_CHECK_NAME, status="COMPLETED", conclusion="FAILURE", workflow="Spoof"),
        _check_run(REVIEW_CHECK_NAME, status="COMPLETED", conclusion="FAILURE", workflow="Spoof"),
        {"__typename": "StatusContext", "context": POLICY_CHECK_NAME, "state": "FAILURE"},
        {"context": POLICY_CHECK_NAME, "state": "FAILURE"},
        {"context": REVIEW_CHECK_NAME, "state": "ERROR"},
        {"__typename": "StatusContext", "context": "pr-ready-guard", "state": "FAILURE"},
        _check_run("pr-ready-guard", status="COMPLETED", conclusion="FAILURE", workflow=""),
        {"__typename": "StatusContext", "context": "ci / pr-ready-guard", "state": "FAILURE"},
        _check_run("ci / pr-ready-guard", status="COMPLETED", conclusion="FAILURE", workflow=""),
    ]
    for spoof in spoof_cases:
        pr = PullRequest(
            author_login="alice",
            base_ref_name="main",
            head_ref_oid=HEAD_SHA,
            is_draft=False,
            status_check_rollup=(passing_ci, spoof),
        )
        assert pr_to_review_snapshot(pr, ignore_in_progress=False).ci_green is False, spoof
        assert pr_to_review_snapshot(pr, ignore_in_progress=True).ci_green is False, spoof

    # Genuine App CheckRuns (no workflowName) for tau / policy and tau / review + workflow
    # pr-ready-guard ARE excluded
    genuine_pr = PullRequest(
        author_login="alice",
        base_ref_name="main",
        head_ref_oid=HEAD_SHA,
        is_draft=False,
        status_check_rollup=(
            passing_ci,
            {
                "__typename": "CheckRun",
                "name": POLICY_CHECK_NAME,
                "workflowName": None,
                "status": "COMPLETED",
                "conclusion": "FAILURE",
                "startedAt": "2026-12-26T10:00:00Z",
            },
            _check_run(REVIEW_CHECK_NAME, status="COMPLETED", conclusion="FAILURE", workflow=""),
            _check_run(
                "pr-ready-guard", status="IN_PROGRESS", conclusion="", workflow="Ready Guard"
            ),
            _check_run("ci / pr-ready-guard", status="IN_PROGRESS", conclusion="", workflow="CI"),
        ),
    )
    assert pr_to_review_snapshot(genuine_pr, ignore_in_progress=False).ci_green is True
    assert pr_to_review_snapshot(genuine_pr, ignore_in_progress=True).ci_green is True

    # Under ignore_in_progress=True, all-SKIPPED completed rollups fail closed
    all_skipped_pr = PullRequest(
        author_login="alice",
        base_ref_name="main",
        head_ref_oid=HEAD_SHA,
        is_draft=False,
        status_check_rollup=(
            _check_run("ci / docs", status="COMPLETED", conclusion="SKIPPED"),
            _check_run("ci / ui", status="COMPLETED", conclusion="SKIPPED"),
        ),
    )
    assert pr_to_review_snapshot(all_skipped_pr, ignore_in_progress=True).ci_green is False
    assert pr_to_review_snapshot(all_skipped_pr, ignore_in_progress=False).ci_green is False

    # SKIPPED + IN_PROGRESS still passes under ignore_in_progress=True
    skipped_and_running_pr = PullRequest(
        author_login="alice",
        base_ref_name="main",
        head_ref_oid=HEAD_SHA,
        is_draft=False,
        status_check_rollup=(
            _check_run("ci / docs", status="COMPLETED", conclusion="SKIPPED"),
            _check_run("ci / tau CI", status="IN_PROGRESS", conclusion=""),
        ),
    )
    assert pr_to_review_snapshot(skipped_and_running_pr, ignore_in_progress=True).ci_green is True

    # Clean Note: state="CLOSED" maps to "unopened"
    closed_pr = PullRequest(
        author_login="alice",
        base_ref_name="main",
        head_ref_oid=HEAD_SHA,
        is_draft=False,
        state="CLOSED",
    )
    assert pr_to_review_snapshot(closed_pr).status == "unopened"


def test_cli_and_app_pr_ready_and_merge_review_quorum_e2e(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    live_model_port = composition.system_model()
    pmap_flags = [
        "--principal-map",
        "e0da-tau[bot]=principal.integrator_app",
        "--principal-map",
        "e0da-review[bot]=principal.reviewer_app",
        "--principal-map",
        "maintainer=principal.human_sovereign",
    ]
    ci_ok = (_check_run("ci / tau CI", status="COMPLETED", conclusion="SUCCESS"),)

    draft_ready_pass = PullRequest(
        author_login="e0da-tau[bot]",
        base_ref_name="main",
        head_ref_oid=HEAD_SHA,
        is_draft=True,
        state="OPEN",
        merge_state_status="CLEAN",
        unresolved_threads=0,
        body=_VALID_PR_BODY,
        reviews=(_review("e0da-review[bot]", "APPROVED", body=_verdict_body(772)),),
        status_check_rollup=ci_ok,
    )
    draft_ready_fail = PullRequest(
        author_login="e0da-tau[bot]",
        base_ref_name="main",
        head_ref_oid=HEAD_SHA,
        is_draft=True,
        state="OPEN",
        merge_state_status="CLEAN",
        unresolved_threads=0,
        body=_VALID_PR_BODY,
        reviews=(),
        status_check_rollup=ci_ok,
    )
    merge_pass = PullRequest(
        author_login="e0da-tau[bot]",
        base_ref_name="main",
        head_ref_oid=HEAD_SHA,
        is_draft=False,
        state="OPEN",
        merge_state_status="CLEAN",
        unresolved_threads=0,
        body=_VALID_PR_BODY,
        reviews=(
            _review(
                "e0da-review[bot]",
                "APPROVED",
                submitted_at="2026-12-26T10:00:00Z",
                body=_verdict_body(772),
            ),
            _review("maintainer", "APPROVED", submitted_at="2026-12-26T10:05:00Z"),
        ),
        status_check_rollup=ci_ok,
    )
    merge_fail = PullRequest(
        author_login="e0da-tau[bot]",
        base_ref_name="main",
        head_ref_oid=HEAD_SHA,
        is_draft=False,
        state="OPEN",
        merge_state_status="CLEAN",
        unresolved_threads=0,
        body=_VALID_PR_BODY,
        reviews=(_review("e0da-review[bot]", "APPROVED", body=_verdict_body(772)),),
        status_check_rollup=ci_ok,
    )

    def _run_cli(argv: list[str]) -> int:
        with pytest.raises(SystemExit) as exc:
            cli_main(argv)
        assert isinstance(exc.value.code, int)
        return exc.value.code

    active_forge: list[_FakeForge] = []

    def _fake_pr_forge(*, repo: str | None = None, authority_mode: str | None = None) -> _FakeForge:
        _ = (repo, authority_mode)
        return active_forge[0]

    monkeypatch.setattr(composition, "pr_authority_mode", lambda: "review_quorum")
    monkeypatch.setattr(composition, "system_model", lambda: live_model_port)
    monkeypatch.setattr(composition, "git", lambda: FakeGit(()))
    monkeypatch.setattr(composition, "pr_forge", _fake_pr_forge)

    # tau pr ready — PASS
    forge_ready_pass = _FakeForge(draft_ready_pass)
    active_forge[:] = [forge_ready_pass]
    assert _run_cli(["pr", "ready", "772", "--repo", "e0da/tau", *pmap_flags]) == 0
    assert forge_ready_pass.marked_ready == [772]

    # tau pr ready — FAIL (missing tier-1 approval)
    forge_ready_fail = _FakeForge(draft_ready_fail)
    active_forge[:] = [forge_ready_fail]
    assert _run_cli(["pr", "ready", "772", "--repo", "e0da/tau", *pmap_flags]) == 1
    assert forge_ready_fail.marked_ready == []
    assert "group.tier_1" in capsys.readouterr().err

    # tau pr ready — malformed --principal-map returns exit 2
    assert _run_cli(["pr", "ready", "772", "--principal-map", "badformat"]) == 2
    assert "Invalid principal mapping" in capsys.readouterr().err

    # tau pr merge — PASS (both tier-1 and tier-2 approvals)
    forge_merge_pass = _FakeForge(merge_pass)
    active_forge[:] = [forge_merge_pass]
    assert _run_cli(["pr", "merge", "772", *pmap_flags]) == 0
    assert forge_merge_pass.merged == [(772, HEAD_SHA)]

    # tau pr merge — FAIL (missing tier-2 human approval)
    forge_merge_fail = _FakeForge(merge_fail)
    active_forge[:] = [forge_merge_fail]
    assert _run_cli(["pr", "merge", "772", *pmap_flags]) == 1
    assert forge_merge_fail.merged == []
    assert "group.tier_2" in capsys.readouterr().err

    # tau pr merge — malformed --principal-map returns exit 2
    assert _run_cli(["pr", "merge", "772", "--principal-map", "badformat"]) == 2
    assert "Invalid principal mapping" in capsys.readouterr().err

    # App-level fail-closed checks when system_model is omitted or policy is unknown
    assert (
        pr_app.ready(
            772,
            gh=_FakeForge(draft_ready_pass),
            git=FakeGit(()),
            authority_mode="review_quorum",
            system_model=None,
        )
        == 1
    )
    assert "system_model port is required" in capsys.readouterr().err
    assert (
        pr_app.merge(
            772,
            gh=_FakeForge(merge_pass),
            git=FakeGit(()),
            authority_mode="review_quorum",
            system_model=live_model_port,
            policy_id="review_policy.unknown",
            principal_map=_PRINCIPAL_MAP,
        )
        == 1
    )
    assert "unknown review policy" in capsys.readouterr().err


def test_pr_review_ports_resolves_origin_repo_slug(monkeypatch: pytest.MonkeyPatch) -> None:
    from tau.adapters import gh_app

    seen_repos: list[str | None] = []

    def _fake_review_token(repo: str | None = None) -> str:
        seen_repos.append(repo)
        return f"tok:{repo}"

    monkeypatch.setattr(composition, "origin_repo_slug", lambda: "e0da/tau")
    monkeypatch.setattr(gh_app, "review_token", _fake_review_token)

    default_ports = composition.pr_review_ports()
    assert default_ports.token() == "tok:e0da/tau"
    assert seen_repos == ["e0da/tau"]

    explicit_ports = composition.pr_review_ports(repo="other/repo")
    assert explicit_ports.token() == "tok:other/repo"
    assert seen_repos == ["e0da/tau", "other/repo"]


def test_app_pr_check_review_policy_post_check_guards_and_immediate_rc(
    capsys: pytest.CaptureFixture[str],
) -> None:
    model_port = _FakeSystemModelPort()

    # Empty / whitespace head_ref_oid fails closed BEFORE calling checks.create(...)
    blank_head_pr = PullRequest(
        author_login="e0da-tau[bot]",
        base_ref_name="main",
        head_ref_oid="   ",
        is_draft=False,
    )
    blank_checks = _FakeChecks()
    rc_blank = pr_app.check(
        772,
        review_policy=True,
        transition="draft_to_ready",
        post_check=True,
        as_json=True,
        repo="e0da/tau",
        gh=_FakeForge(blank_head_pr),
        git=FakeGit(()),
        system_model=model_port,
        checks=blank_checks,
        token=lambda: "tok",
    )
    assert rc_blank == 1
    assert blank_checks.calls == []
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "head SHA is missing" in captured.err

    # Non-zero checks.create(...) returns rc immediately without emitting policy output
    valid_pr = PullRequest(
        author_login="e0da-tau[bot]",
        base_ref_name="main",
        head_ref_oid=HEAD_SHA,
        is_draft=False,
        unresolved_threads=0,
        reviews=(_review("e0da-review[bot]", "APPROVED"),),
        status_check_rollup=(_check_run("ci / tau CI", status="COMPLETED", conclusion="SUCCESS"),),
    )
    failing_checks = _FakeChecks(rc=7)
    rc_fail_post = pr_app.check(
        772,
        review_policy=True,
        transition="draft_to_ready",
        post_check=True,
        principal_map=_PRINCIPAL_MAP,
        as_json=True,
        repo="e0da/tau",
        gh=_FakeForge(valid_pr),
        git=FakeGit(()),
        system_model=model_port,
        checks=failing_checks,
        token=lambda: "tok",
    )
    assert rc_fail_post == 7
    assert len(failing_checks.calls) == 1
    assert capsys.readouterr().out == ""


def test_repo_ruleset_sync_error_cites_model_0026_or_0023(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tau.app import repo as repo_app

    def _synthetic_violations(
        ruleset: Mapping[str, Any],
        *,
        authority_mode: str = "three_principal",
        required_approvals: int | None = None,
    ) -> list[str]:
        _ = (ruleset, authority_mode, required_approvals)
        return ["synthetic violation"]

    monkeypatch.setattr(repo_app, "validate_ruleset_invariants", _synthetic_violations)
    with pytest.raises(ValueError, match="Desired ruleset violates Model 0026 invariants"):
        repo_ruleset_sync(
            "e0da/tau",
            review_app_id=424242,
            authority_mode="review_quorum",
            rulesets=_FakeRulesets(),
        )
    with pytest.raises(ValueError, match="Desired ruleset violates Model 0023 invariants"):
        repo_ruleset_sync(
            "e0da/tau",
            review_app_id=424242,
            authority_mode="three_principal",
            rulesets=_FakeRulesets(),
        )


def test_review_quorum_ready_exempts_pinned_policy_check_while_merge_and_three_principal_enforce(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """review_quorum ready exempts tau / policy; merge and three_principal fail closed."""
    model_port = _FakeSystemModelPort()
    policy_required = {
        "main": (
            RequiredCheck(context=POLICY_CHECK_NAME, integration_id=999001),
            RequiredCheck(context="ci / tau CI", integration_id=15368),
        )
    }

    def _pinned_run(
        name: str,
        *,
        app_id: int,
        workflow: str,
        conclusion: str = "SUCCESS",
    ) -> dict[str, object]:
        return {
            **_check_run(name, status="COMPLETED", conclusion=conclusion, workflow=workflow),
            "appId": app_id,
        }

    ci_ok = _pinned_run("ci / tau CI", app_id=15368, workflow="GitHub Actions")
    ci_fail = _pinned_run(
        "ci / tau CI", app_id=15368, workflow="GitHub Actions", conclusion="FAILURE"
    )
    policy_ok = _pinned_run(POLICY_CHECK_NAME, app_id=999001, workflow="")
    policy_fail = _pinned_run(POLICY_CHECK_NAME, app_id=999001, workflow="", conclusion="FAILURE")
    policy_skipped = _pinned_run(
        POLICY_CHECK_NAME, app_id=999001, workflow="", conclusion="SKIPPED"
    )
    policy_wrong_app = _pinned_run(POLICY_CHECK_NAME, app_id=777777, workflow="")
    review_ok = _pinned_run(REVIEW_CHECK_NAME, app_id=999001, workflow="")
    review_wrong_app = _pinned_run(REVIEW_CHECK_NAME, app_id=777777, workflow="")

    def _draft_pr(rollup: tuple[dict[str, object], ...]) -> PullRequest:
        return PullRequest(
            author_login="e0da-tau[bot]",
            base_ref_name="main",
            head_ref_oid=HEAD_SHA,
            is_draft=True,
            state="OPEN",
            merge_state_status="DRAFT",
            unresolved_threads=0,
            body=_VALID_PR_BODY,
            reviews=(_review("e0da-review[bot]", "APPROVED", body=_verdict_body(827)),),
            status_check_rollup=rollup,
        )

    def _ready_pr(rollup: tuple[dict[str, object], ...]) -> PullRequest:
        return PullRequest(
            author_login="e0da-tau[bot]",
            base_ref_name="main",
            head_ref_oid=HEAD_SHA,
            is_draft=False,
            state="OPEN",
            merge_state_status="CLEAN",
            unresolved_threads=0,
            body=_VALID_PR_BODY,
            reviews=(
                _review(
                    "e0da-review[bot]",
                    "APPROVED",
                    submitted_at="2026-12-26T10:00:00Z",
                    body=_verdict_body(827),
                ),
                _review("maintainer", "APPROVED", submitted_at="2026-12-26T10:05:00Z"),
            ),
            status_check_rollup=rollup,
        )

    # 1. review_quorum `tau pr ready` succeeds on Draft PR when tau / policy is absent or failing
    forge_ready_absent = _FakeForge(_draft_pr((ci_ok,)), required_check_specs=policy_required)
    rc_ready_absent = pr_app.ready(
        827,
        gh=forge_ready_absent,
        git=FakeGit(()),
        authority_mode="review_quorum",
        system_model=model_port,
        principal_map=_PRINCIPAL_MAP,
    )
    assert rc_ready_absent == 0, capsys.readouterr().err
    assert forge_ready_absent.marked_ready == [827]

    forge_ready_failing_policy = _FakeForge(
        _draft_pr((ci_ok, policy_fail)), required_check_specs=policy_required
    )
    rc_ready_failing_policy = pr_app.ready(
        827,
        gh=forge_ready_failing_policy,
        git=FakeGit(()),
        authority_mode="review_quorum",
        system_model=model_port,
        principal_map=_PRINCIPAL_MAP,
    )
    assert rc_ready_failing_policy == 0, capsys.readouterr().err
    assert forge_ready_failing_policy.marked_ready == [827]

    # Still fails on Draft PR when ci / tau CI is missing or failing
    for bad_ci_rollup in ((), (ci_fail,)):
        forge_bad_ci = _FakeForge(_draft_pr(bad_ci_rollup), required_check_specs=policy_required)
        rc_bad_ci = pr_app.ready(
            827,
            gh=forge_bad_ci,
            git=FakeGit(()),
            authority_mode="review_quorum",
            system_model=model_port,
            principal_map=_PRINCIPAL_MAP,
        )
        assert rc_bad_ci == 1
        assert forge_bad_ci.marked_ready == []
        assert "ci / tau CI" in capsys.readouterr().err

    # 2. review_quorum `tau pr merge` fails closed unless pinned tau / policy (appId=999001) passes
    for bad_policy_rollup, expected_substr in (
        ((ci_ok,), "not observed"),
        ((ci_ok, policy_fail), "FAILURE"),
        ((ci_ok, policy_skipped), "SKIPPED"),
        ((ci_ok, policy_wrong_app), "999001"),
    ):
        forge_bad_merge = _FakeForge(
            _ready_pr(bad_policy_rollup), required_check_specs=policy_required
        )
        rc_bad_merge = pr_app.merge(
            827,
            gh=forge_bad_merge,
            git=FakeGit(()),
            authority_mode="review_quorum",
            system_model=model_port,
            principal_map=_PRINCIPAL_MAP,
        )
        assert rc_bad_merge == 1
        assert forge_bad_merge.merged == []
        err = capsys.readouterr().err
        assert POLICY_CHECK_NAME in err
        assert expected_substr in err

    forge_good_merge = _FakeForge(
        _ready_pr((ci_ok, policy_ok)), required_check_specs=policy_required
    )
    rc_good_merge = pr_app.merge(
        827,
        gh=forge_good_merge,
        git=FakeGit(()),
        authority_mode="review_quorum",
        system_model=model_port,
        principal_map=_PRINCIPAL_MAP,
    )
    assert rc_good_merge == 0, capsys.readouterr().err
    assert forge_good_merge.merged == [(827, HEAD_SHA)]

    # 3. three_principal `tau pr ready` enforces pinned tau / review and never exempts tau / policy
    three_principal_required = {
        "main": (
            RequiredCheck(context=REVIEW_CHECK_NAME, integration_id=999001),
            RequiredCheck(context="ci / tau CI", integration_id=15368),
        )
    }
    forge_tp_wrong_review = _FakeForge(
        _draft_pr((ci_ok, review_wrong_app)), required_check_specs=three_principal_required
    )
    assert (
        pr_app.ready(
            827,
            gh=forge_tp_wrong_review,
            git=FakeGit(()),
            authority_mode="three_principal",
        )
        == 1
    )
    assert forge_tp_wrong_review.marked_ready == []
    assert "999001" in capsys.readouterr().err

    forge_tp_ok = _FakeForge(
        PullRequest(
            author_login="e0da-tau[bot]",
            base_ref_name="main",
            head_ref_oid=HEAD_SHA,
            is_draft=True,
            state="OPEN",
            merge_state_status="DRAFT",
            unresolved_threads=0,
            body=_VALID_PR_BODY,
            reviews=(
                _review(
                    "e0da-review[bot]",
                    "COMMENTED",
                    body=f"Reviewer: e0da-review[bot]\n\n{_verdict_body(827)}",
                ),
            ),
            status_check_rollup=(
                ci_ok,
                {
                    **review_ok,
                    "headSha": HEAD_SHA,
                    "output": {"summary": f"Reviewer: e0da-review[bot]\n\n{_verdict_body(827)}"},
                },
            ),
        ),
        required_check_specs=three_principal_required,
    )
    assert (
        pr_app.ready(
            827,
            gh=forge_tp_ok,
            git=FakeGit(()),
            authority_mode="three_principal",
        )
        == 0
    )
    assert forge_tp_ok.marked_ready == [827]

    # If three_principal repo requires tau / policy, it is NOT exempted on Draft PR
    forge_tp_policy = _FakeForge(
        _draft_pr((ci_ok, review_ok)),
        required_check_specs={
            "main": (
                RequiredCheck(context=REVIEW_CHECK_NAME, integration_id=999001),
                RequiredCheck(context=POLICY_CHECK_NAME, integration_id=999001),
                RequiredCheck(context="ci / tau CI", integration_id=15368),
            )
        },
    )
    assert (
        pr_app.ready(
            827,
            gh=forge_tp_policy,
            git=FakeGit(()),
            authority_mode="three_principal",
        )
        == 1
    )
    assert forge_tp_policy.marked_ready == []
    assert POLICY_CHECK_NAME in capsys.readouterr().err
