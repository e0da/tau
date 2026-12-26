"""Golden conformance and unit tests for py/tau/domain/review_policy.py (#772)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

import pytest

from tau.contracts.system_model import (
    CapabilityName,
    DraftToReadyPolicySpec,
    MergeMethod,
    PrincipalKind,
    PrincipalSpec,
    QuorumRequirementSpec,
    ReadyToMergePolicySpec,
    ReviewGroupMemberKind,
    ReviewGroupSpec,
    ReviewPolicySpec,
    StackedMergeMethod,
)
from tau.domain.review_policy import (
    PolicyTransition,
    PrincipalReview,
    PrLifecycleStatus,
    PrReviewSnapshot,
    QuorumSlotResult,
    ReviewVerdict,
    _resolve_reviewer_state,  # pyright: ignore[reportPrivateUsage]
    evaluate_draft_to_ready,
    evaluate_ready_to_merge,
    glob_matches_path,
    render_policy_summary,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
CASES_PATH = REPO_ROOT / "schemas" / "conformance" / "review_policy" / "cases.json"


def _load_suite() -> dict[str, Any]:
    return cast(dict[str, Any], json.loads(CASES_PATH.read_text(encoding="utf-8")))


def _parse_principals(raw: dict[str, Any] | None) -> dict[str, PrincipalSpec] | None:
    if raw is None:
        return None
    return {
        pid: PrincipalSpec(
            id=pid,
            kind=cast(PrincipalKind, spec["kind"]),
            trust_boundary=str(spec["trust_boundary"]),
            capabilities=tuple(cast(list[CapabilityName], spec["capabilities"])),
            description=str(spec["description"]),
        )
        for pid, spec in raw.items()
    }


def _parse_groups(raw: dict[str, Any]) -> dict[str, ReviewGroupSpec]:
    return {
        gid: ReviewGroupSpec(
            id=gid,
            description=str(spec["description"]),
            trust_boundary=str(spec["trust_boundary"]),
            member_kind=cast(ReviewGroupMemberKind, spec["member_kind"]),
            members=tuple(str(m) for m in spec["members"]),
        )
        for gid, spec in raw.items()
    }


def _parse_quorum(raw: dict[str, Any]) -> QuorumRequirementSpec:
    return QuorumRequirementSpec(
        group=str(raw["group"]),
        min_approvals=int(raw["min_approvals"]),
        exclude_author=bool(raw.get("exclude_author", True)),
        allow_overlap=bool(raw.get("allow_overlap", False)),
        path_globs=tuple(str(g) for g in raw.get("path_globs", ())),
    )


def _parse_policy(raw: dict[str, Any]) -> ReviewPolicySpec:
    d2r = raw["draft_to_ready"]
    r2m = raw["ready_to_merge"]
    return ReviewPolicySpec(
        id=str(raw["id"]),
        description=str(raw["description"]),
        trust_boundary=str(raw["trust_boundary"]),
        draft_to_ready=DraftToReadyPolicySpec(
            quorums=tuple(_parse_quorum(q) for q in d2r["quorums"]),
            require_ci_green=bool(d2r.get("require_ci_green", True)),
            require_zero_unresolved_threads=bool(d2r.get("require_zero_unresolved_threads", True)),
            require_zero_changes_requested=bool(d2r.get("require_zero_changes_requested", True)),
            require_zero_unresolved_decisions=bool(
                d2r.get("require_zero_unresolved_decisions", True)
            ),
        ),
        ready_to_merge=ReadyToMergePolicySpec(
            require_draft_to_ready=bool(r2m.get("require_draft_to_ready", True)),
            quorums=tuple(_parse_quorum(q) for q in r2m["quorums"]),
            stacked_merge_method=cast(StackedMergeMethod, r2m["stacked_merge_method"]),
            standalone_merge_method=cast(MergeMethod, r2m["standalone_merge_method"]),
        ),
    )


def _parse_snapshot(raw: dict[str, Any]) -> PrReviewSnapshot:
    reviews = tuple(
        PrincipalReview(
            principal_id=str(r["principal_id"]),
            verdict=cast(ReviewVerdict, r["verdict"]),
            head_id=str(r["head_id"]),
            seq=int(r["seq"]),
        )
        for r in raw.get("reviews", ())
    )
    head_order_raw = raw.get("head_order")
    head_order: dict[str, int] | None = None
    if isinstance(head_order_raw, dict):
        typed_order = cast(dict[str, Any], head_order_raw)
        head_order = {str(k): int(v) for k, v in typed_order.items()}
    merge_method = cast(MergeMethod | None, raw.get("merge_method"))
    return PrReviewSnapshot(
        status=cast(PrLifecycleStatus, raw["status"]),
        author=str(raw["author"]),
        head_id=str(raw["head_id"]),
        ci_green=bool(raw["ci_green"]),
        open_threads=int(raw["open_threads"]),
        unresolved_decisions=int(raw["unresolved_decisions"]),
        reviews=reviews,
        changed_files=tuple(str(f) for f in raw.get("changed_files", ())),
        same_change_heads=frozenset(str(h) for h in raw.get("same_change_heads", ())),
        stacked=bool(raw.get("stacked", False)),
        merge_method=merge_method,
        head_order=head_order,
    )


SUITE = _load_suite()


@pytest.mark.parametrize("case", SUITE["cases"], ids=[c["id"] for c in SUITE["cases"]])
def test_review_policy_golden_conformance_cases(case: dict[str, Any]) -> None:
    policy = _parse_policy(case.get("policy", SUITE["default_policy"]))
    groups = _parse_groups(case.get("review_groups", SUITE["default_review_groups"]))
    principals = _parse_principals(
        case["principals"] if "principals" in case else SUITE["default_principals"]
    )
    snapshot = _parse_snapshot(case["snapshot"])

    if case["transition"] == "draft_to_ready":
        result = evaluate_draft_to_ready(policy, groups, snapshot, principals=principals)
    else:
        assert case["transition"] == "ready_to_merge"
        result = evaluate_ready_to_merge(policy, groups, snapshot, principals=principals)

    assert result.passed is case["expect_passed"], (
        f"[{case['id']}] expected passed={case['expect_passed']}, got {result}"
    )

    by_slot: dict[tuple[PolicyTransition, str], QuorumSlotResult] = {
        (slot.stage, slot.group): slot for slot in result.slots
    }
    assert len(by_slot) == len(result.slots), f"[{case['id']}] duplicate (stage, group) slot"

    def _resolve_slot(key: str) -> QuorumSlotResult:
        if "/" in key:
            stage_raw, group_id = key.split("/", 1)
            slot_key = (cast(PolicyTransition, stage_raw), group_id)
            assert slot_key in by_slot, f"missing slot {slot_key}"
            return by_slot[slot_key]
        matches = [slot for (_, grp), slot in by_slot.items() if grp == key]
        assert len(matches) == 1, f"expected unique slot for {key!r}, found {len(matches)}"
        return matches[0]

    for slot_key, expected_assigned in case.get("expect_assigned", {}).items():
        assert list(_resolve_slot(slot_key).assigned_approvers) == expected_assigned

    for slot_key in case.get("expect_inactive_groups", ()):
        slot = _resolve_slot(slot_key)
        assert not slot.active
        assert slot.satisfied

    joined_errors = "\n".join(result.errors)
    for expected_sub in case.get("expect_error_substrings", ()):
        assert expected_sub in joined_errors, (
            f"[{case['id']}] expected {expected_sub!r} in errors:\n{joined_errors}"
        )


@pytest.mark.parametrize(
    ("pattern", "path", "expected"),
    [
        ("schemas/**", "schemas/models.cue", True),
        ("schemas/**", "schemas/conformance/review_policy/cases.json", True),
        ("schemas/**", "schemas", False),
        ("schemas/**", "docs/schemas/models.cue", False),
        ("a/**/b", "a/b", True),
        ("a/**/b", "a/x/b", True),
        ("a/**/b", "a/x/y/b", True),
        ("a/**/b", "a/x/c", False),
        ("**/security.py", "security.py", True),
        ("**/security.py", "py/tau/security.py", True),
        ("auth/*.py", "auth/login.py", True),
        ("auth/*.py", "auth/sub/login.py", False),
        ("py/tau/domain/pr_?.py", "py/tau/domain/pr_1.py", True),
        ("./schemas/*.cue", "./schemas/models.cue", True),
        ("security/**", "/./security/a.py", True),
        ("security/**", "security/./a.py", True),
        ("security/**", "../security/a.py", False),
        ("security/**", "security/../a.py", False),
        ("../security/**", "security/a.py", False),
        ("security/", "security", False),
        ("security/", "security/a.py", True),
        ("security/", "security/sub/a.py", True),
        ("security/**/", "security", False),
        ("security/**/", "security/a.py", True),
        ("", "a/b.py", False),
        ("schemas/**", "", False),
        ("**", "README.md", True),
    ],
)
def test_glob_matches_path(pattern: str, path: str, expected: bool) -> None:
    assert glob_matches_path(pattern, path) is expected


def _default_fixtures() -> tuple[
    ReviewPolicySpec,
    dict[str, ReviewGroupSpec],
    dict[str, PrincipalSpec],
]:
    policy = _parse_policy(SUITE["default_policy"])
    groups = _parse_groups(SUITE["default_review_groups"])
    principals = _parse_principals(SUITE["default_principals"])
    assert principals is not None
    return policy, groups, principals


def test_allow_overlap_quorum_reuses_approver_without_consuming_disjoint_slot() -> None:
    policy, groups, principals = _default_fixtures()
    overlap_policy = ReviewPolicySpec(
        id="review_policy.overlap_audit",
        description="Overlap-permitted security audit quorum",
        trust_boundary="boundary.primary",
        draft_to_ready=policy.draft_to_ready,
        ready_to_merge=ReadyToMergePolicySpec(
            require_draft_to_ready=True,
            quorums=(
                QuorumRequirementSpec(group="group.tier_2", min_approvals=1, allow_overlap=False),
                QuorumRequirementSpec(
                    group="group.security",
                    min_approvals=1,
                    allow_overlap=True,
                    path_globs=("security/**",),
                ),
            ),
            stacked_merge_method="merge",
            standalone_merge_method="squash",
        ),
    )
    snap = PrReviewSnapshot(
        status="ready",
        author="integrator_bot",
        head_id="h1",
        ci_green=True,
        open_threads=0,
        unresolved_decisions=0,
        reviews=(
            PrincipalReview("bot_r1", "APPROVED", "h1", 1),
            PrincipalReview("human_1", "APPROVED", "h1", 2),
        ),
        changed_files=("security/vault.py",),
    )
    res = evaluate_ready_to_merge(overlap_policy, groups, snap, principals=principals)
    assert res.passed
    by_slot = {(s.stage, s.group): s for s in res.slots}
    assert by_slot[("ready_to_merge", "group.tier_2")].assigned_approvers == ("human_1",)
    assert by_slot[("ready_to_merge", "group.security")].assigned_approvers == ("human_1",)


def test_duplicate_seq_breaks_tie_fail_closed_for_changes_requested() -> None:
    policy, groups, principals = _default_fixtures()
    snap = PrReviewSnapshot(
        status="draft",
        author="integrator_bot",
        head_id="h2",
        ci_green=True,
        open_threads=0,
        unresolved_decisions=0,
        reviews=(
            PrincipalReview("bot_r1", "CHANGES_REQUESTED", "h1", 5),
            PrincipalReview("bot_r1", "APPROVED", "h2", 5),
        ),
        head_order={"h1": 1, "h2": 2},
    )
    res = evaluate_draft_to_ready(policy, groups, snap, principals=principals)
    assert not res.passed
    assert any("active CHANGES_REQUESTED from: bot_r1" in e for e in res.errors)


def test_changes_requested_head_order_edge_cases() -> None:
    policy, groups, principals = _default_fixtures()
    # Without head_order: distinct head clears RC, same head does not.
    snap_distinct_no_order = PrReviewSnapshot(
        status="draft",
        author="integrator_bot",
        head_id="h2",
        ci_green=True,
        open_threads=0,
        unresolved_decisions=0,
        reviews=(
            PrincipalReview("bot_r1", "CHANGES_REQUESTED", "h1", 1),
            PrincipalReview("bot_r1", "APPROVED", "h2", 2),
        ),
        head_order=None,
    )
    assert evaluate_draft_to_ready(
        policy, groups, snap_distinct_no_order, principals=principals
    ).passed

    # With head_order missing one of the heads: fail closed.
    snap_missing_head = PrReviewSnapshot(
        status="draft",
        author="integrator_bot",
        head_id="h2",
        ci_green=True,
        open_threads=0,
        unresolved_decisions=0,
        reviews=(
            PrincipalReview("bot_r1", "CHANGES_REQUESTED", "h1", 1),
            PrincipalReview("bot_r1", "APPROVED", "h2", 2),
        ),
        head_order={"h2": 2},
    )
    res_missing = evaluate_draft_to_ready(policy, groups, snap_missing_head, principals=principals)
    assert not res_missing.passed
    assert any("CHANGES_REQUESTED" in e for e in res_missing.errors)

    # With head_order where approval head is older than RC head: fail closed.
    snap_older_head = PrReviewSnapshot(
        status="draft",
        author="integrator_bot",
        head_id="h1",
        ci_green=True,
        open_threads=0,
        unresolved_decisions=0,
        reviews=(
            PrincipalReview("bot_r1", "CHANGES_REQUESTED", "h2", 1),
            PrincipalReview("bot_r1", "APPROVED", "h1", 2),
        ),
        head_order={"h1": 1, "h2": 2},
    )
    assert not evaluate_draft_to_ready(
        policy, groups, snap_older_head, principals=principals
    ).passed

    # Without head_order: RC on current_head ("h2") followed by APPROVED on "h1" stays BLOCKED.
    snap_rc_current_approved_old = PrReviewSnapshot(
        status="draft",
        author="integrator_bot",
        head_id="h2",
        ci_green=True,
        open_threads=0,
        unresolved_decisions=0,
        reviews=(
            PrincipalReview("bot_r1", "CHANGES_REQUESTED", "h2", 1),
            PrincipalReview("bot_r1", "APPROVED", "h1", 2),
        ),
        head_order=None,
    )
    res_rc_current = evaluate_draft_to_ready(
        policy, groups, snap_rc_current_approved_old, principals=principals
    )
    assert not res_rc_current.passed
    assert any("active CHANGES_REQUESTED from: bot_r1" in e for e in res_rc_current.errors)

    # Without head_order: APPROVED on a non-current head ("h3") never clears RC on "h1".
    snap_non_current_approval = PrReviewSnapshot(
        status="draft",
        author="integrator_bot",
        head_id="h2",
        ci_green=True,
        open_threads=0,
        unresolved_decisions=0,
        reviews=(
            PrincipalReview("bot_r1", "CHANGES_REQUESTED", "h1", 1),
            PrincipalReview("bot_r1", "APPROVED", "h3", 2),
        ),
        same_change_heads=frozenset({"h3"}),
        head_order=None,
    )
    res_non_current = evaluate_draft_to_ready(
        policy, groups, snap_non_current_approval, principals=principals
    )
    assert not res_non_current.passed
    assert any("active CHANGES_REQUESTED from: bot_r1" in e for e in res_non_current.errors)

    # Multi-RC watermark: RC on h3 then RC on older h1 cannot be cleared by APPROVED on h2.
    snap_multi_rc_watermark = PrReviewSnapshot(
        status="draft",
        author="integrator_bot",
        head_id="h2",
        ci_green=True,
        open_threads=0,
        unresolved_decisions=0,
        reviews=(
            PrincipalReview("bot_r1", "CHANGES_REQUESTED", "h3", 1),
            PrincipalReview("bot_r1", "CHANGES_REQUESTED", "h1", 2),
            PrincipalReview("bot_r1", "APPROVED", "h2", 3),
        ),
        head_order={"h1": 1, "h2": 2, "h3": 3},
    )
    res_multi_rc = evaluate_draft_to_ready(
        policy, groups, snap_multi_rc_watermark, principals=principals
    )
    assert not res_multi_rc.passed
    assert any("active CHANGES_REQUESTED from: bot_r1" in e for e in res_multi_rc.errors)


def test_status_and_ci_and_optional_decision_gates() -> None:
    policy, groups, principals = _default_fixtures()
    base = PrReviewSnapshot(
        status="unopened",
        author="integrator_bot",
        head_id="h1",
        ci_green=False,
        open_threads=0,
        unresolved_decisions=1,
        reviews=(PrincipalReview("bot_r1", "APPROVED", "h1", 1),),
    )
    res = evaluate_draft_to_ready(policy, groups, base, principals=principals)
    assert not res.passed
    assert any("cannot satisfy draft_to_ready" in e for e in res.errors)
    assert any("CI must be green" in e for e in res.errors)
    assert any("unresolved decision(s)" in e for e in res.errors)

    # Disabling optional require_zero_unresolved_decisions permits unresolved_decisions > 0.
    relaxed = ReviewPolicySpec(
        id=policy.id,
        description=policy.description,
        trust_boundary=policy.trust_boundary,
        draft_to_ready=DraftToReadyPolicySpec(
            quorums=policy.draft_to_ready.quorums,
            require_zero_unresolved_decisions=False,
        ),
        ready_to_merge=policy.ready_to_merge,
    )
    snap_dec = PrReviewSnapshot(
        status="draft",
        author="integrator_bot",
        head_id="h1",
        ci_green=True,
        open_threads=0,
        unresolved_decisions=2,
        reviews=(PrincipalReview("bot_r1", "APPROVED", "h1", 1),),
    )
    assert evaluate_draft_to_ready(relaxed, groups, snap_dec, principals=principals).passed


def test_fail_closed_on_malformed_snapshot_and_policy_and_principals() -> None:
    policy, groups, principals = _default_fixtures()

    # Malformed snapshot: empty head_id, negative counters, empty review fields.
    bad_snap = PrReviewSnapshot(
        status="draft",
        author="integrator_bot",
        head_id="   ",
        ci_green=True,
        open_threads=-1,
        unresolved_decisions=-2,
        reviews=(PrincipalReview("", "APPROVED", "", 1),),
    )
    res_snap = evaluate_draft_to_ready(policy, groups, bad_snap)
    assert not res_snap.passed
    assert res_snap.slots == ()
    assert len(res_snap.errors) == 4

    # Malformed draft_to_ready flags + empty quorums.
    bad_d2r = ReviewPolicySpec(
        id="review_policy.bad_d2r",
        description="Bad flags",
        trust_boundary="boundary.primary",
        draft_to_ready=DraftToReadyPolicySpec(
            quorums=(),
            require_ci_green=False,
            require_zero_unresolved_threads=False,
            require_zero_changes_requested=False,
        ),
        ready_to_merge=policy.ready_to_merge,
    )
    good_snap = PrReviewSnapshot(
        status="ready",
        author="integrator_bot",
        head_id="h1",
        ci_green=True,
        open_threads=0,
        unresolved_decisions=0,
    )
    res_d2r = evaluate_draft_to_ready(bad_d2r, groups, good_snap)
    assert not res_d2r.passed
    assert len(res_d2r.errors) == 4

    # Duplicate groups, unknown group, min_approvals < 1, exclude_author=False.
    bad_quorums = ReviewPolicySpec(
        id="review_policy.bad_q",
        description="Bad quorums",
        trust_boundary="boundary.primary",
        draft_to_ready=DraftToReadyPolicySpec(
            quorums=(
                QuorumRequirementSpec(group="group.unknown", min_approvals=0, exclude_author=False),
                QuorumRequirementSpec(group="group.unknown", min_approvals=1, exclude_author=True),
            )
        ),
        ready_to_merge=ReadyToMergePolicySpec(
            require_draft_to_ready=False,
            quorums=(QuorumRequirementSpec(group="group.tier_1", min_approvals=1),),
            stacked_merge_method="merge",
            standalone_merge_method="squash",
        ),
    )
    res_r2m = evaluate_ready_to_merge(bad_quorums, groups, good_snap)
    assert not res_r2m.passed
    joined = "\n".join(res_r2m.errors)
    assert "duplicate review group" in joined
    assert "unknown review group" in joined
    assert "min_approvals must be >= 1" in joined
    assert "exclude_author=True" in joined
    assert "require_draft_to_ready=True" in joined
    assert "unconditional human_sovereign quorum" in joined

    # Cross-boundary group, empty group members, unknown principal, boundary/kind mismatch.
    bad_groups = {
        "group.bad_tb": ReviewGroupSpec(
            id="group.bad_tb",
            description="Wrong boundary & empty",
            trust_boundary="boundary.external",
            member_kind="human_sovereign",
            members=(),
        ),
        "group.bad_members": ReviewGroupSpec(
            id="group.bad_members",
            description="Bad member specs",
            trust_boundary="boundary.primary",
            member_kind="human_sovereign",
            members=("ghost", "ext_human", "bot_r1"),
        ),
    }
    bad_principals = dict(principals)
    bad_principals["ext_human"] = PrincipalSpec(
        id="ext_human",
        kind="human_sovereign",
        trust_boundary="boundary.external",
        capabilities=("approve_pr",),
        description="External human",
    )
    bad_member_policy = ReviewPolicySpec(
        id="review_policy.bad_members",
        description="Bad members",
        trust_boundary="boundary.primary",
        draft_to_ready=DraftToReadyPolicySpec(
            quorums=(QuorumRequirementSpec(group="group.bad_tb", min_approvals=1),)
        ),
        ready_to_merge=ReadyToMergePolicySpec(
            require_draft_to_ready=True,
            quorums=(QuorumRequirementSpec(group="group.bad_members", min_approvals=1),),
            stacked_merge_method="merge",
            standalone_merge_method="squash",
        ),
    )
    res_members = evaluate_ready_to_merge(
        bad_member_policy, bad_groups, good_snap, principals=bad_principals
    )
    assert not res_members.passed
    joined_m = "\n".join(res_members.errors)
    assert "does not match policy" in joined_m
    assert "must declare at least one member" in joined_m
    assert "unknown principal 'ghost'" in joined_m
    assert "does not match review group 'group.bad_members'" in joined_m
    assert "member_kind 'human_sovereign'" in joined_m


def test_render_policy_summary_covers_pass_fail_skip_and_errors() -> None:
    policy, groups, principals = _default_fixtures()

    snap_pass = PrReviewSnapshot(
        status="ready",
        author="integrator_bot",
        head_id="h1",
        ci_green=True,
        open_threads=0,
        unresolved_decisions=0,
        reviews=(
            PrincipalReview("bot_r1", "APPROVED", "h1", 1),
            PrincipalReview("human_1", "APPROVED", "h1", 2),
        ),
        changed_files=("README.md",),
    )
    ev_pass = evaluate_ready_to_merge(policy, groups, snap_pass, principals=principals)
    summary_pass = render_policy_summary(ev_pass)
    assert "### Review Policy: `ready_to_merge` — PASS" in summary_pass
    assert "[PASS] `draft_to_ready` / `group.tier_1`: 1/1 (`bot_r1`)" in summary_pass
    assert "[PASS] `ready_to_merge` / `group.tier_2`: 1/1 (`human_1`)" in summary_pass
    assert "[SKIP] `ready_to_merge` / `group.security`: inactive" in summary_pass
    assert "Blocking errors" not in summary_pass

    snap_fail = PrReviewSnapshot(
        status="draft",
        author="integrator_bot",
        head_id="h1",
        ci_green=True,
        open_threads=0,
        unresolved_decisions=0,
        reviews=(PrincipalReview("bot_r1", "APPROVED", "h1", 1),),
        changed_files=("security/auth.py",),
    )
    ev_fail = evaluate_ready_to_merge(policy, groups, snap_fail, principals=principals)
    summary_fail = render_policy_summary(ev_fail)
    assert "### Review Policy: `ready_to_merge` — FAIL" in summary_fail
    assert "[FAIL] `ready_to_merge` / `group.tier_2`: 0/1 (none)" in summary_fail
    assert "**Blocking errors:**" in summary_fail

    # Validation error with empty slots renders cleanly without empty slot section.
    bad_snap = PrReviewSnapshot(
        status="draft",
        author="integrator_bot",
        head_id="",
        ci_green=True,
        open_threads=0,
        unresolved_decisions=0,
    )
    ev_bad = evaluate_draft_to_ready(policy, groups, bad_snap)
    summary_bad = render_policy_summary(ev_bad)
    assert "### Review Policy: `draft_to_ready` — FAIL" in summary_bad
    assert "- snapshot head_id must be non-empty" in summary_bad


@pytest.mark.parametrize("bad_verdict", ["COMMENTED", "DISMISSED"])
def test_invalid_review_verdict_fails_closed_and_never_clears_rc(bad_verdict: str) -> None:
    policy, groups, principals = _default_fixtures()
    reviews = (
        PrincipalReview("bot_r1", "CHANGES_REQUESTED", "h1", 1),
        PrincipalReview("bot_r1", cast(ReviewVerdict, bad_verdict), "h2", 2),
    )
    snap = PrReviewSnapshot(
        status="draft",
        author="integrator_bot",
        head_id="h2",
        ci_green=True,
        open_threads=0,
        unresolved_decisions=0,
        reviews=reviews,
        head_order={"h1": 1, "h2": 2},
    )
    res = evaluate_draft_to_ready(policy, groups, snap, principals=principals)
    assert not res.passed
    assert res.slots == ()
    assert any("must be 'APPROVED' or 'CHANGES_REQUESTED'" in e for e in res.errors)

    # Defense-in-depth: even bypassing validation, _resolve_reviewer_state never clears RC.
    latest, has_rc = _resolve_reviewer_state(reviews, {"h1": 1, "h2": 2}, current_head="h2")
    assert has_rc is True
    assert latest is not None
    assert latest.verdict == "CHANGES_REQUESTED"


@pytest.mark.parametrize("bad_author", ["", "   "])
def test_empty_snapshot_author_fails_closed(bad_author: str) -> None:
    policy, groups, principals = _default_fixtures()
    snap = PrReviewSnapshot(
        status="draft",
        author=bad_author,
        head_id="h1",
        ci_green=True,
        open_threads=0,
        unresolved_decisions=0,
        reviews=(PrincipalReview("bot_r1", "APPROVED", "h1", 1),),
    )
    res = evaluate_draft_to_ready(policy, groups, snap, principals=principals)
    assert not res.passed
    assert res.slots == ()
    assert "snapshot author must be non-empty" in res.errors


def test_cue_parity_merge_methods_and_empty_path_globs_fail_closed() -> None:
    _policy, groups, principals = _default_fixtures()
    snap = PrReviewSnapshot(
        status="ready",
        author="integrator_bot",
        head_id="h1",
        ci_green=True,
        open_threads=0,
        unresolved_decisions=0,
        reviews=(
            PrincipalReview("bot_r1", "APPROVED", "h1", 1),
            PrincipalReview("human_1", "APPROVED", "h1", 2),
        ),
    )
    bad_policy = ReviewPolicySpec(
        id="review_policy.bad_cue_parity",
        description="Invalid merge methods and empty path_globs",
        trust_boundary="boundary.primary",
        draft_to_ready=DraftToReadyPolicySpec(
            quorums=(
                QuorumRequirementSpec(
                    group="group.tier_1",
                    min_approvals=1,
                    path_globs=("py/**", "   "),
                ),
            )
        ),
        ready_to_merge=ReadyToMergePolicySpec(
            require_draft_to_ready=True,
            quorums=(
                QuorumRequirementSpec(
                    group="group.tier_2",
                    min_approvals=1,
                    path_globs=(),
                ),
                QuorumRequirementSpec(
                    group="group.security",
                    min_approvals=1,
                    path_globs=("",),
                ),
            ),
            stacked_merge_method=cast(StackedMergeMethod, "squash"),
            standalone_merge_method=cast(MergeMethod, "fast-forward"),
        ),
    )
    res = evaluate_ready_to_merge(bad_policy, groups, snap, principals=principals)
    assert not res.passed
    assert res.slots == ()
    joined = "\n".join(res.errors)
    assert "stacked_merge_method 'squash' must be 'merge' or 'rebase'" in joined
    assert "standalone_merge_method 'fast-forward' must be 'merge', 'squash', or 'rebase'" in joined
    assert "quorum 'group.tier_1' path_globs[1] must be non-empty" in joined
    assert "quorum 'group.security' path_globs[0] must be non-empty" in joined
