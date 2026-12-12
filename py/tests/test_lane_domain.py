"""Unit tests for tau.domain.lane state machine, reconciliation, and planning."""

from __future__ import annotations

import pytest

from tau.contracts.lane import (
    ActionKind,
    DriftKind,
    LaneRecord,
    LaneState,
    ObservedBranch,
    ObservedClone,
    ObservedPane,
    ObservedPR,
    ObservedWorktree,
    ObservedWorld,
    ResourceKind,
    ResourceRef,
    WipPolicy,
)
from tau.domain.lane import (
    LaneTransitionError,
    RetireRefusedError,
    can_transition,
    is_within_agent_root,
    plan_retire,
    plan_tidy,
    reconcile,
    validate_transition,
)

POLICY = WipPolicy(agent_root="/Users/alice/src/agents", max_awaiting_review=4)


def test_legal_and_illegal_state_transitions() -> None:
    assert can_transition(LaneState.PROVISIONED, LaneState.ACTIVE)
    assert can_transition(LaneState.ACTIVE, LaneState.WAITING)
    assert can_transition(LaneState.WAITING, LaneState.ACTIVE)
    assert can_transition(LaneState.ACTIVE, LaneState.IDLE)
    assert can_transition(LaneState.IDLE, LaneState.ACTIVE)
    assert can_transition(LaneState.IDLE, LaneState.RETIRED)
    assert not can_transition(LaneState.PROVISIONED, LaneState.IDLE)
    assert not can_transition(LaneState.RETIRED, LaneState.ACTIVE)

    with pytest.raises(LaneTransitionError):
        validate_transition(LaneState.RETIRED, LaneState.ACTIVE)


def test_is_within_agent_root_rejects_sibling_prefix() -> None:
    assert is_within_agent_root("/Users/alice/src/agents/tau.1", "/Users/alice/src/agents")
    assert is_within_agent_root("/Users/alice/src/agents", "/Users/alice/src/agents")
    assert not is_within_agent_root("/Users/alice/src/agents-other/tau", "/Users/alice/src/agents")
    assert not is_within_agent_root("/Users/alice/src/tau", "/Users/alice/src/agents")


def test_reconcile_pane_orphaned_and_wrong_place_and_retired_ignored() -> None:
    retired = LaneRecord(
        lane_id="lane-old",
        task="old",
        repo="tau",
        harness="claude",
        host="mac",
        state=LaneState.RETIRED,
        resources=(ResourceRef(kind=ResourceKind.PANE, id="pane-orphan", host="mac"),),
    )
    active = LaneRecord(
        lane_id="lane-bad-cwd",
        task="t",
        repo="tau",
        harness="claude",
        host="mac",
        state=LaneState.ACTIVE,
        resources=(ResourceRef(kind=ResourceKind.PANE, id="pane-bad", host="mac"),),
    )
    obs = ObservedWorld(
        panes=(
            ObservedPane(
                pane_id="pane-orphan",
                host="mac",
                cwd="/Users/alice/src/agents/tau",
                command="claude",
                screen_status="idle",
            ),
            ObservedPane(pane_id="pane-bad", host="mac", cwd="/Users/alice/src/tau"),
        ),
        worktrees=(
            ObservedWorktree(
                path="/Users/alice/src/agents/tau.orphan",
                repo="tau",
                branch="feat/clean",
                host="mac",
                clean=True,
                unpushed_count=0,
            ),
            ObservedWorktree(
                path="/Users/alice/src/agents/tau.dirty",
                repo="tau",
                branch="feat/dirty",
                host="mac",
                clean=False,
                unpushed_count=0,
            ),
        ),
        extra_resources=(ResourceRef(kind="pgcow_db", id="db-1", host="mac"),),
    )
    res = reconcile((retired, active), obs, POLICY)
    kinds = {(d.kind, d.target) for d in res.drifts}
    assert (DriftKind.ORPHANED_RESOURCE, "pane-orphan") in kinds
    assert (DriftKind.WRONG_PLACE, "/Users/alice/src/tau") in kinds
    assert (DriftKind.ORPHANED_RESOURCE, "/Users/alice/src/agents/tau.orphan") in kinds
    assert (DriftKind.ORPHANED_RESOURCE, "/Users/alice/src/agents/tau.dirty") in kinds
    assert (DriftKind.ORPHANED_RESOURCE, "pgcow_db:db-1") in kinds

    tidy = plan_tidy((retired, active), obs, POLICY)
    targets = {(a.kind, a.target) for a in tidy}
    assert (ActionKind.CLOSE_PANE, "pane-orphan") in targets
    assert (ActionKind.REMOVE_WORKTREE, "/Users/alice/src/agents/tau.orphan") in targets
    assert all(a.target != "/Users/alice/src/agents/tau.dirty" for a in tidy)


def test_idle_lane_drift_and_tidy_plan() -> None:
    idle = LaneRecord(
        lane_id="lane-idle",
        task="none",
        repo="tau",
        harness="codex",
        host="puck",
        state=LaneState.IDLE,
    )
    res = reconcile((idle,), ObservedWorld(), POLICY)
    assert any(d.kind == DriftKind.IDLE_LANE and d.lane_id == "lane-idle" for d in res.drifts)

    tidy = plan_tidy((idle,), ObservedWorld(), POLICY)
    assert [a.kind for a in tidy] == [ActionKind.WRITE_HANDOFF, ActionKind.RETIRE_LANE]


def test_plan_retire_releases_all_resource_kinds_and_checks_unpushed() -> None:
    lane = LaneRecord(
        lane_id="lane-full",
        task="t",
        repo="tau",
        harness="claude",
        host="puck",
        state=LaneState.ACTIVE,
        resources=(
            ResourceRef(kind=ResourceKind.PANE, id="pane-1", host="puck"),
            ResourceRef(
                kind=ResourceKind.WORKTREE, id="/Users/alice/src/agents/tau.full", host="puck"
            ),
            ResourceRef(kind=ResourceKind.BRANCH, id="tau:feat/full", host="puck"),
            ResourceRef(kind="pgcow_db", id="db-full", host="puck"),
            ResourceRef(kind=ResourceKind.PR, id="tau#7"),
        ),
    )
    obs_unpushed = ObservedWorld(
        worktrees=(
            ObservedWorktree(
                path="/Users/alice/src/agents/tau.full",
                repo="tau",
                branch="feat/full",
                host="puck",
                clean=True,
                unpushed_count=2,
            ),
        ),
        branches=(ObservedBranch(repo="tau", branch="feat/full", host="puck", unpushed_count=2),),
        prs=(ObservedPR(repo="tau", number=7, branch="feat/full", state="merged"),),
    )
    with pytest.raises(RetireRefusedError):
        plan_retire(lane, obs_unpushed, POLICY)

    obs_clean = ObservedWorld(
        panes=(
            ObservedPane(pane_id="pane-1", host="puck", cwd="/Users/alice/src/agents/tau.full"),
        ),
        worktrees=(
            ObservedWorktree(
                path="/Users/alice/src/agents/tau.full",
                repo="tau",
                branch="feat/full",
                host="puck",
                clean=True,
                unpushed_count=0,
            ),
        ),
        branches=(ObservedBranch(repo="tau", branch="feat/full", host="puck", unpushed_count=0),),
        prs=(ObservedPR(repo="tau", number=7, branch="feat/full", state="merged"),),
    )
    plan = plan_retire(lane, obs_clean, POLICY)
    assert [a.kind for a in plan] == [
        ActionKind.WRITE_HANDOFF,
        ActionKind.CLOSE_PANE,
        ActionKind.REMOVE_WORKTREE,
        ActionKind.DELETE_BRANCH,
        ActionKind.RELEASE_RESOURCE,
        ActionKind.RETIRE_LANE,
    ]


def test_is_within_agent_root_rejects_traversal_and_relative_paths() -> None:
    assert not is_within_agent_root(
        "/Users/alice/src/agents/../personal", "/Users/alice/src/agents"
    )
    assert not is_within_agent_root("relative/path", "/Users/alice/src/agents")


def test_out_of_root_orphan_pane_is_wrong_place_and_not_closed() -> None:
    obs = ObservedWorld(
        panes=(ObservedPane(pane_id="pane-personal", host="mac", cwd="/Users/alice/src/tau"),)
    )
    res = reconcile((), obs, POLICY)
    assert any(
        d.kind == DriftKind.WRONG_PLACE and d.target == "/Users/alice/src/tau" for d in res.drifts
    )
    assert plan_tidy((), obs, POLICY) == ()


def test_multihost_branch_safety_and_unobserved_retire_guard() -> None:
    lane_a = LaneRecord(
        lane_id="lane-a",
        task="t",
        repo="tau",
        harness="claude",
        host="host-a",
        state=LaneState.ACTIVE,
        resources=(ResourceRef(kind=ResourceKind.BRANCH, id="tau:feat/x", host="host-a"),),
    )
    obs = ObservedWorld(
        branches=(
            ObservedBranch(
                repo="tau", branch="feat/x", host="host-a", unpushed_count=2, clean=True
            ),
            ObservedBranch(
                repo="tau", branch="feat/x", host="host-b", unpushed_count=0, clean=True
            ),
        )
    )
    with pytest.raises(RetireRefusedError):
        plan_retire(lane_a, obs, POLICY)

    # Unobserved branch on host-a requires --hand-off-to and is not scheduled for deletion
    with pytest.raises(RetireRefusedError):
        plan_retire(lane_a, ObservedWorld(), POLICY)
    plan_unobserved = plan_retire(lane_a, ObservedWorld(), POLICY, hand_off_to="alice")
    assert all(a.kind != ActionKind.DELETE_BRANCH for a in plan_unobserved)


def test_idle_lane_with_open_pr_not_retired_by_tidy() -> None:
    idle_with_pr = LaneRecord(
        lane_id="lane-idle-pr",
        task="t",
        repo="tau",
        harness="codex",
        host="puck",
        state=LaneState.IDLE,
        resources=(ResourceRef(kind=ResourceKind.PR, id="tau#55"),),
    )
    obs = ObservedWorld(prs=(ObservedPR(repo="tau", number=55, branch="feat/55", state="open"),))
    assert plan_tidy((idle_with_pr,), obs, POLICY) == ()


def test_reconcile_clones_unowned_prs_and_ownership_conflicts() -> None:
    lane1 = LaneRecord(
        lane_id="lane-1",
        task="t1",
        repo="tau",
        harness="claude",
        host="mac",
        state=LaneState.ACTIVE,
        resources=(ResourceRef(kind=ResourceKind.PANE, id="pane-dup", host="mac"),),
    )
    lane2 = LaneRecord(
        lane_id="lane-2",
        task="t2",
        repo="tau",
        harness="claude",
        host="mac",
        state=LaneState.ACTIVE,
        resources=(ResourceRef(kind=ResourceKind.PANE, id="pane-dup", host="mac"),),
    )
    obs = ObservedWorld(
        clones=(
            ObservedClone(path="/Users/alice/src/agents/tau", repo="tau", host="mac"),
            ObservedClone(path="/Users/alice/src/tau", repo="tau", host="mac"),
        ),
        prs=(ObservedPR(repo="tau", number=88, branch="feat/unowned", state="open"),),
    )
    res = reconcile((lane1, lane2), obs, POLICY)
    kinds = {(d.kind, d.target) for d in res.drifts}
    assert (DriftKind.OWNERSHIP_CONFLICT, "pane:pane-dup") in kinds
    assert (DriftKind.ORPHANED_RESOURCE, "/Users/alice/src/agents/tau") in kinds
    assert (DriftKind.WRONG_PLACE, "/Users/alice/src/tau") in kinds
    assert (DriftKind.ORPHANED_RESOURCE, "tau#88") in kinds


def test_tidy_suppresses_cleanup_for_contested_branch() -> None:
    lane_merged = LaneRecord(
        lane_id="lane-merged",
        task="t1",
        repo="tau",
        harness="claude",
        host="mac",
        state=LaneState.ACTIVE,
        resources=(
            ResourceRef(kind=ResourceKind.BRANCH, id="tau:feat/shared", host="mac"),
            ResourceRef(kind=ResourceKind.PR, id="tau#10"),
        ),
    )
    lane_active = LaneRecord(
        lane_id="lane-active",
        task="t2",
        repo="tau",
        harness="claude",
        host="mac",
        state=LaneState.ACTIVE,
        resources=(ResourceRef(kind=ResourceKind.BRANCH, id="tau:feat/shared", host="mac"),),
    )
    obs = ObservedWorld(
        branches=(ObservedBranch(repo="tau", branch="feat/shared", host="mac", unpushed_count=0),),
        prs=(ObservedPR(repo="tau", number=10, branch="feat/shared", state="merged"),),
    )
    res = reconcile((lane_merged, lane_active), obs, POLICY)
    assert any(d.kind == DriftKind.OWNERSHIP_CONFLICT for d in res.drifts)
    assert plan_tidy((lane_merged, lane_active), obs, POLICY) == ()


def test_retire_and_tidy_require_observed_in_root_pane() -> None:
    lane = LaneRecord(
        lane_id="lane-pane",
        task="t",
        repo="tau",
        harness="claude",
        host="mac",
        state=LaneState.ACTIVE,
        resources=(ResourceRef(kind=ResourceKind.PANE, id="pane-x", host="mac"),),
    )
    # Out-of-root pane is not closed on retire
    obs_out = ObservedWorld(
        panes=(ObservedPane(pane_id="pane-x", host="mac", cwd="/Users/alice/src/personal"),)
    )
    assert all(a.kind != ActionKind.CLOSE_PANE for a in plan_retire(lane, obs_out, POLICY))

    # Unobserved pane is not closed on retire
    assert all(a.kind != ActionKind.CLOSE_PANE for a in plan_retire(lane, ObservedWorld(), POLICY))

    # Orphan pane with unknown cwd (None) is not closed by tidy
    obs_unknown = ObservedWorld(panes=(ObservedPane(pane_id="pane-u", host="mac", cwd=None),))
    assert plan_tidy((), obs_unknown, POLICY) == ()
