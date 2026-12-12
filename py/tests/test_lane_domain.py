"""Unit tests for tau.domain.lane state machine, reconciliation, and planning."""

from __future__ import annotations

import pytest

from tau.contracts.lane import (
    ActionKind,
    DriftKind,
    LaneRecord,
    LaneState,
    ObservedBranch,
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
            ObservedPane(pane_id="pane-orphan", host="mac", cwd="/Users/alice/src/agents/tau"),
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
