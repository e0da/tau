"""Tests that lane PR observation IO lives in `tau.app.lane`, not `tau.composition`."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from tau import composition
from tau.app.lane import ObserveDeps, observe
from tau.contracts.git import BranchInfo, WorktreeInfo
from tau.contracts.harness import ScreenState, ScreenStatus
from tau.contracts.lane import LaneRecord, LaneState, ResourceKind, ResourceRef, WipPolicy
from tau.contracts.pr import PRRef, PullRequest


@dataclass
class _FakePulls:
    open_list: list[PRRef]
    details: dict[int, PullRequest]

    def open_prs(self) -> list[PRRef]:
        return list(self.open_list)

    def view_pr(self, pr_number: int) -> PullRequest:
        return self.details[pr_number]


class _FakeStore:
    def __init__(self, lanes: tuple[LaneRecord, ...]) -> None:
        self._lanes = lanes

    def list_lanes(self) -> tuple[LaneRecord, ...]:
        return self._lanes

    def get_lane(self, lane_id: str) -> LaneRecord | None:
        return next((lane for lane in self._lanes if lane.lane_id == lane_id), None)

    def create_lane(self, record: LaneRecord) -> bool:
        return True

    def update_lane_if(self, expected: LaneRecord, updated: LaneRecord) -> bool:
        return True

    def put_lane(self, record: LaneRecord) -> None:
        return None


class _FakeGitWorkspace:
    def list_clones(self, root: str) -> tuple[str, ...]:
        return ()

    def list_worktrees(self, repo: str) -> tuple[WorktreeInfo, ...]:
        return ()

    def list_branches(self, repo: str) -> tuple[BranchInfo, ...]:
        return ()

    def add_worktree(self, repo: str, path: str, branch: str, base: str = "origin/main") -> None:
        return None

    def remove_worktree(self, repo: str, path: str) -> None:
        return None

    def delete_branch(self, repo: str, branch: str) -> None:
        return None


def test_observe_resolves_open_and_recorded_prs_in_app_layer(tmp_path: Path) -> None:
    lane = LaneRecord(
        lane_id="lane-1",
        task="task-1",
        repo="tau",
        harness="codex",
        host="local",
        state=LaneState.ACTIVE,
        resources=(
            ResourceRef(kind=ResourceKind.PR, id="e0da/other#99"),
            ResourceRef(kind=ResourceKind.PR, id="tau#10"),
        ),
    )
    tau_pulls = _FakePulls(
        open_list=[PRRef(number=10, base="main", head="feat/ten", draft=False)],
        details={10: PullRequest(head_ref_name="feat/ten", review_decision="REVIEW_REQUIRED")},
    )
    other_pulls = _FakePulls(
        open_list=[],
        details={99: PullRequest(head_ref_name="fix/other", state="MERGED")},
    )

    def pulls_for_repo(repo: str | None) -> _FakePulls:
        return other_pulls if repo == "e0da/other" else tau_pulls

    deps = ObserveDeps(
        hosts=(),
        git_workspace=_FakeGitWorkspace(),
        local_host="local",
        classify_screen=lambda _: ScreenState(status=ScreenStatus.IDLE),
        pulls_for_repo=pulls_for_repo,
        repo="e0da/tau",
        repo_label="tau",
    )
    report = observe(_FakeStore((lane,)), deps, WipPolicy(agent_root=str(tmp_path)))
    by_ref = {pr.ref_id: pr for pr in report.observed.prs}
    assert by_ref["tau#10"].awaiting_human_review is True
    assert by_ref["tau#10"].state == "open"
    assert by_ref["e0da/other#99"].branch == "fix/other"
    assert by_ref["e0da/other#99"].state == "merged"
    assert by_ref["e0da/other#99"].awaiting_human_review is False


def test_composition_does_not_define_resolve_recorded_prs() -> None:
    assert not hasattr(composition, "_resolve_recorded_prs")
