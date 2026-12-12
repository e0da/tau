"""Tests for `tau lane observe` use case (read-only, --adopt, --json)."""

from __future__ import annotations

import json

from tau.adapters.harness import classify_any_screen
from tau.app.lane import ObserveDeps, observe
from tau.contracts.git import BranchInfo, WorktreeInfo
from tau.contracts.lane import DriftKind, LaneRecord, WipPolicy
from tau.contracts.terminal import PaneInfo
from tau.entrypoints.cli import format_observe_json, format_observe_text


class InMemoryLaneStore:
    def __init__(self, initial: tuple[LaneRecord, ...] = ()) -> None:
        self._lanes: dict[str, LaneRecord] = {lane.lane_id: lane for lane in initial}

    def list_lanes(self) -> tuple[LaneRecord, ...]:
        return tuple(self._lanes[k] for k in sorted(self._lanes))

    def get_lane(self, lane_id: str) -> LaneRecord | None:
        return self._lanes.get(lane_id)

    def create_lane(self, record: LaneRecord) -> bool:
        if record.lane_id in self._lanes:
            return False
        self._lanes[record.lane_id] = record
        return True

    def update_lane_if(self, expected: LaneRecord, updated: LaneRecord) -> bool:
        if self._lanes.get(expected.lane_id) != expected:
            return False
        self._lanes[updated.lane_id] = updated
        return True

    def put_lane(self, record: LaneRecord) -> None:
        self._lanes[record.lane_id] = record


class FakeTerminalHost:
    def __init__(self, host: str, panes: tuple[PaneInfo, ...], screens: dict[str, str]) -> None:
        self._host = host
        self._panes = panes
        self._screens = screens

    @property
    def host(self) -> str:
        return self._host

    def list_panes(self) -> tuple[PaneInfo, ...]:
        return self._panes

    def capture(self, pane_id: str, lines: int = 80) -> str:
        del lines
        return self._screens.get(pane_id, "")

    def send(self, pane_id: str, text: str) -> None:
        del pane_id, text

    def send_key(self, pane_id: str, key: str) -> None:
        del pane_id, key

    def open_pane(self, cmd: tuple[str, ...], cwd: str, label: str) -> str:
        del cmd, cwd, label
        return "block:new"

    def close_pane(self, pane_id: str) -> None:
        del pane_id


class FakeGitWorkspace:
    def __init__(
        self,
        clones: tuple[str, ...],
        worktrees: dict[str, tuple[WorktreeInfo, ...]],
        branches: dict[str, tuple[BranchInfo, ...]],
    ) -> None:
        self._clones = clones
        self._worktrees = worktrees
        self._branches = branches

    def list_clones(self, root: str) -> tuple[str, ...]:
        del root
        return self._clones

    def list_worktrees(self, repo: str) -> tuple[WorktreeInfo, ...]:
        return self._worktrees.get(repo, ())

    def list_branches(self, repo: str) -> tuple[BranchInfo, ...]:
        return self._branches.get(repo, ())

    def add_worktree(self, repo: str, path: str, branch: str, base: str = "origin/main") -> None:
        del repo, path, branch, base

    def remove_worktree(self, repo: str, path: str) -> None:
        del repo, path

    def delete_branch(self, repo: str, branch: str) -> None:
        del repo, branch


def test_observe_and_adopt_and_formatters() -> None:
    policy = WipPolicy(agent_root="/Users/alice/src/agents", max_awaiting_review=4)
    wt_path = "/Users/alice/src/agents/tau.wt1"
    store = InMemoryLaneStore()
    host = FakeTerminalHost(
        host="mac",
        panes=(PaneInfo(pane_id="block:1", host="mac", cwd=wt_path, label="wt1"),),
        screens={"block:1": "Do you trust the files in this folder?"},
    )
    git_ws = FakeGitWorkspace(
        clones=("/Users/alice/src/agents/tau",),
        worktrees={
            "/Users/alice/src/agents/tau": (
                WorktreeInfo(
                    path=wt_path, repo="tau", branch="feat/a", clean=True, unpushed_count=0
                ),
            )
        },
        branches={
            "/Users/alice/src/agents/tau": (
                BranchInfo(repo="tau", branch="feat/a", unpushed_count=0),
            )
        },
    )

    deps = ObserveDeps(
        hosts=(host,),
        git_workspace=git_ws,
        local_host="mac",
        classify_screen=classify_any_screen,
    )

    # Read-only observe reports orphans without mutating store
    report = observe(store, deps, policy, adopt=False)
    assert report.adopted == ()
    assert store.list_lanes() == ()
    assert any(d.kind == DriftKind.ORPHANED_RESOURCE for d in report.reconcile.drifts)

    # With --adopt, unambiguous pane+worktree pair is adopted and stuck harness is reported
    adopted_report = observe(store, deps, policy, adopt=True)
    assert len(adopted_report.adopted) == 1
    adopted_id = adopted_report.adopted[0].lane_id
    assert adopted_id.startswith("adopted-mac-tau.wt1-")
    assert any(d.kind == DriftKind.STUCK_HARNESS for d in adopted_report.reconcile.drifts)

    text = format_observe_text(adopted_report)
    assert adopted_id in text
    assert "resources=[" in text
    assert "stuck_harness" in text

    parsed = json.loads(format_observe_json(adopted_report))
    assert parsed["adopted"] == [adopted_id]
    assert parsed["lanes"][0]["resources"]
    assert any(d["kind"] == "stuck_harness" for d in parsed["drifts"])
