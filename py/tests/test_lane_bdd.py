"""Executable BDD tests for docs/specs/lane.feature (TEP-0346)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from tau.contracts.lane import (
    ActionKind,
    LaneRecord,
    LaneState,
    ObservedBranch,
    ObservedPane,
    ObservedPR,
    ObservedWorktree,
    ObservedWorld,
    PlanAction,
    ReconcileResult,
    ResourceKind,
    ResourceRef,
    WipPolicy,
)
from tau.domain.lane import RetireRefusedError, plan_retire, plan_tidy, reconcile

_FEATURE = Path(__file__).resolve().parents[2] / "docs" / "specs" / "lane.feature"
scenarios(str(_FEATURE))


@dataclass
class LaneCtx:
    agent_root: str = "/Users/alice/src/agents"
    wip_cap: int = 4
    recorded: list[LaneRecord] = field(default_factory=list)
    observed: ObservedWorld = field(default_factory=ObservedWorld)
    result: ReconcileResult | None = None
    tidy_plan: tuple[PlanAction, ...] = ()
    retire_plan: tuple[PlanAction, ...] = ()
    retire_error: Exception | None = None


@pytest.fixture
def ctx() -> LaneCtx:
    return LaneCtx()


@given(parsers.parse('the configured agent root is "{root}"'))
def given_agent_root(ctx: LaneCtx, root: str) -> None:
    ctx.agent_root = root


@given("no lanes are recorded")
def given_no_lanes(ctx: LaneCtx) -> None:
    ctx.recorded = []


@given(parsers.parse("the WIP cap is {cap:d} PRs awaiting human review"))
def given_wip_cap(ctx: LaneCtx, cap: int) -> None:
    ctx.wip_cap = cap


@given(parsers.parse('a recorded active lane "{lane_id}" owns worktree "{path}"'))
def given_lane_owns_worktree(ctx: LaneCtx, lane_id: str, path: str) -> None:
    ctx.recorded.append(
        LaneRecord(
            lane_id=lane_id,
            task="task-1",
            repo="tau",
            harness="claude",
            host="mac",
            state=LaneState.ACTIVE,
            resources=(ResourceRef(kind=ResourceKind.WORKTREE, id=path, host="mac"),),
        )
    )


@given(parsers.parse('a recorded active lane "{lane_id}" owns pane "{pane_id}"'))
def given_lane_owns_pane(ctx: LaneCtx, lane_id: str, pane_id: str) -> None:
    ctx.recorded.append(
        LaneRecord(
            lane_id=lane_id,
            task="task-2",
            repo="tau",
            harness="claude",
            host="mac",
            state=LaneState.ACTIVE,
            resources=(ResourceRef(kind=ResourceKind.PANE, id=pane_id, host="mac"),),
        )
    )


@given(
    parsers.parse(
        'a recorded active lane "{lane_id}" owns worktree "{wt}" and branch "{br}" and PR "{pr}"'
    )
)
def given_lane_owns_wt_br_pr(ctx: LaneCtx, lane_id: str, wt: str, br: str, pr: str) -> None:
    ctx.recorded.append(
        LaneRecord(
            lane_id=lane_id,
            task="task-done",
            repo="tau",
            harness="claude",
            host="mac",
            state=LaneState.ACTIVE,
            resources=(
                ResourceRef(kind=ResourceKind.WORKTREE, id=wt, host="mac"),
                ResourceRef(kind=ResourceKind.BRANCH, id=br, host="mac"),
                ResourceRef(kind=ResourceKind.PR, id=pr),
            ),
        )
    )


@given(parsers.parse('a recorded active lane "{lane_id}" owns PR "{pr}"'))
def given_lane_owns_pr(ctx: LaneCtx, lane_id: str, pr: str) -> None:
    ctx.recorded.append(
        LaneRecord(
            lane_id=lane_id,
            task="task-open",
            repo="tau",
            harness="claude",
            host="mac",
            state=LaneState.ACTIVE,
            resources=(
                ResourceRef(kind=ResourceKind.PANE, id="pane-open", host="mac"),
                ResourceRef(kind=ResourceKind.PR, id=pr),
            ),
        )
    )


def _run_reconcile(ctx: LaneCtx) -> None:
    policy = WipPolicy(agent_root=ctx.agent_root, max_awaiting_review=ctx.wip_cap)
    ctx.result = reconcile(tuple(ctx.recorded), ctx.observed, policy)
    ctx.tidy_plan = plan_tidy(tuple(ctx.recorded), ctx.observed, policy)


@when(parsers.parse('the reconciler observes worktree "{path}" on branch "{branch}"'))
def when_observes_worktree(ctx: LaneCtx, path: str, branch: str) -> None:
    ctx.observed = ObservedWorld(
        worktrees=(ObservedWorktree(path=path, repo="tau", branch=branch, host="mac"),)
    )
    _run_reconcile(ctx)


@when(
    parsers.parse(
        'the reconciler observes pane "{pane_id}" stuck on "{stuck_kind}" with text "{text}"'
    )
)
def when_observes_stuck_pane(ctx: LaneCtx, pane_id: str, stuck_kind: str, text: str) -> None:
    ctx.observed = ObservedWorld(
        panes=(
            ObservedPane(
                pane_id=pane_id,
                host="mac",
                cwd=f"{ctx.agent_root}/tau.lane-2",
                screen_status="stuck",
                stuck_kind=stuck_kind,
                screen_snippet=text,
            ),
        )
    )
    _run_reconcile(ctx)


@when("the reconciler observes 2 orphaned branches:")
def when_observes_orphaned_branches(ctx: LaneCtx, datatable: list[list[str]]) -> None:
    headers = datatable[0]
    branches: list[ObservedBranch] = []
    for row in datatable[1:]:
        rec = dict(zip(headers, row, strict=True))
        branches.append(
            ObservedBranch(
                repo=rec["repo"],
                branch=rec["branch"],
                host="mac",
                unpushed_count=int(rec["unpushed"]),
                clean=rec["clean"].lower() == "true",
            )
        )
    ctx.observed = ObservedWorld(branches=tuple(branches))
    _run_reconcile(ctx)


@when(
    parsers.parse(
        'the reconciler observes PR "{pr_ref}" is merged and worktree "{wt}" is clean '
        "with 0 unpushed commits"
    )
)
def when_observes_merged_pr(ctx: LaneCtx, pr_ref: str, wt: str) -> None:
    repo, num = pr_ref.split("#", 1)
    ctx.observed = ObservedWorld(
        worktrees=(
            ObservedWorktree(
                path=wt, repo=repo, branch="feat/done", host="mac", clean=True, unpushed_count=0
            ),
        ),
        branches=(
            ObservedBranch(repo=repo, branch="feat/done", host="mac", unpushed_count=0, clean=True),
        ),
        prs=(ObservedPR(repo=repo, number=int(num), branch="feat/done", state="merged"),),
    )
    _run_reconcile(ctx)


@when(parsers.parse("the reconciler observes {count:d} open PRs awaiting human review"))
def when_observes_open_prs(ctx: LaneCtx, count: int) -> None:
    prs = tuple(
        ObservedPR(
            repo="tau",
            number=100 + i,
            branch=f"feat/pr-{i}",
            state="open",
            awaiting_human_review=True,
        )
        for i in range(count)
    )
    ctx.observed = ObservedWorld(prs=prs)
    _run_reconcile(ctx)


@when(
    parsers.parse(
        'planning retirement for "{lane_id}" without a handoff owner while PR "{pr_ref}" is open'
    )
)
def when_retire_without_owner(ctx: LaneCtx, lane_id: str, pr_ref: str) -> None:
    repo, num = pr_ref.split("#", 1)
    lane = next(r for r in ctx.recorded if r.lane_id == lane_id)
    obs = ObservedWorld(
        prs=(ObservedPR(repo=repo, number=int(num), branch="feat/open", state="open"),)
    )
    policy = WipPolicy(agent_root=ctx.agent_root, max_awaiting_review=ctx.wip_cap)
    ctx.retire_error = None
    try:
        ctx.retire_plan = plan_retire(lane, obs, policy, hand_off_to=None)
    except RetireRefusedError as exc:
        ctx.retire_error = exc


@when(
    parsers.parse(
        'planning retirement for "{lane_id}" with handoff owner "{owner}" '
        'while PR "{pr_ref}" is open'
    )
)
def when_retire_with_owner(ctx: LaneCtx, lane_id: str, owner: str, pr_ref: str) -> None:
    repo, num = pr_ref.split("#", 1)
    lane = next(r for r in ctx.recorded if r.lane_id == lane_id)
    obs = ObservedWorld(
        panes=(ObservedPane(pane_id="pane-open", host="mac", cwd=f"{ctx.agent_root}/tau.open"),),
        prs=(ObservedPR(repo=repo, number=int(num), branch="feat/open", state="open"),),
    )
    policy = WipPolicy(agent_root=ctx.agent_root, max_awaiting_review=ctx.wip_cap)
    ctx.retire_error = None
    ctx.retire_plan = plan_retire(lane, obs, policy, hand_off_to=owner)


@then(parsers.parse('drift includes "{kind}" for "{target}"'))
def then_drift_includes_target(ctx: LaneCtx, kind: str, target: str) -> None:
    assert ctx.result is not None
    assert any(d.kind == kind and d.target == target for d in ctx.result.drifts), ctx.result.drifts


@then(parsers.parse('drift includes "{kind}" for "{target}" mentioning "{snippet}"'))
def then_drift_mentions_snippet(ctx: LaneCtx, kind: str, target: str, snippet: str) -> None:
    assert ctx.result is not None
    matches = [d for d in ctx.result.drifts if d.kind == kind and d.target == target]
    assert matches, ctx.result.drifts
    assert any(d.screen_snippet and snippet in d.screen_snippet for d in matches)


@then(parsers.parse('drift includes "{kind}" for "{target}" with unpushed count {count:d}'))
def then_drift_unpushed_count(ctx: LaneCtx, kind: str, target: str, count: int) -> None:
    assert ctx.result is not None
    matches = [d for d in ctx.result.drifts if d.kind == kind and d.target == target]
    assert matches, ctx.result.drifts
    assert any(d.unpushed_count == count for d in matches)


@then(parsers.parse('drift includes "{kind}"'))
def then_drift_includes_kind(ctx: LaneCtx, kind: str) -> None:
    assert ctx.result is not None
    assert any(d.kind == kind for d in ctx.result.drifts), ctx.result.drifts


@then(parsers.parse('the tidy plan contains no destructive action for "{target}"'))
def then_tidy_no_destructive(ctx: LaneCtx, target: str) -> None:
    assert not any(a.target == target for a in ctx.tidy_plan), ctx.tidy_plan


@then(parsers.parse('the tidy plan deletes branch "{target}"'))
def then_tidy_deletes_branch(ctx: LaneCtx, target: str) -> None:
    assert any(a.kind == ActionKind.DELETE_BRANCH and a.target == target for a in ctx.tidy_plan), (
        ctx.tidy_plan
    )


@then(parsers.parse('the tidy plan removes worktree "{wt}" and branch "{br}"'))
def then_tidy_removes_wt_and_br(ctx: LaneCtx, wt: str, br: str) -> None:
    assert any(a.kind == ActionKind.REMOVE_WORKTREE and a.target == wt for a in ctx.tidy_plan)
    assert any(a.kind == ActionKind.DELETE_BRANCH and a.target == br for a in ctx.tidy_plan)


@then("retirement is refused because a handoff owner is required")
def then_retire_refused(ctx: LaneCtx) -> None:
    assert isinstance(ctx.retire_error, RetireRefusedError)


@then("the retire plan writes the handoff before releasing resources")
def then_retire_writes_handoff_first(ctx: LaneCtx) -> None:
    assert ctx.retire_error is None
    first = ctx.retire_plan[0]
    assert first.kind == ActionKind.WRITE_HANDOFF
    assert first.handoff is not None
    assert first.handoff.hand_off_to == "alice"
    assert first.handoff.open_prs == ("tau#99",)
    assert ctx.retire_plan[-1].kind == ActionKind.RETIRE_LANE
    assert any(a.kind == ActionKind.CLOSE_PANE for a in ctx.retire_plan[1:-1])
