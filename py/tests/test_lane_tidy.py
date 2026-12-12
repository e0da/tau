"""Tests for `tau lane tidy` (dry-run default, --apply execution, formatters)."""

from __future__ import annotations

import json

from tau.adapters.harness import classify_any_screen
from tau.app.lane import ObserveDeps, tidy
from tau.contracts.git import BranchInfo, WorktreeInfo
from tau.contracts.lane import ActionKind, LaneRecord, LaneState, WipPolicy
from tau.contracts.terminal import PaneInfo
from tau.entrypoints.cli import format_tidy_json, format_tidy_text


class RecordingStore:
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


class RecordingTerminalHost:
    def __init__(self, host: str, panes: tuple[PaneInfo, ...]) -> None:
        self._host = host
        self._panes = panes
        self.closed: list[str] = []

    @property
    def host(self) -> str:
        return self._host

    def list_panes(self) -> tuple[PaneInfo, ...]:
        return self._panes

    def capture(self, pane_id: str, lines: int = 80) -> str:
        del lines
        if pane_id == "block:live":
            return "child job output\nsession ended"
        if pane_id == "block:heredoc":
            return "cat > claude-notes.md <<'EOF_INPUT'\n>"
        return "Claude Code · ? for shortcuts\n\u276f"

    def send(self, pane_id: str, text: str) -> None:
        del pane_id, text

    def send_key(self, pane_id: str, key: str) -> None:
        del pane_id, key

    def open_pane(self, cmd: tuple[str, ...], cwd: str, label: str) -> str:
        del cmd, cwd, label
        return "block:new"

    def close_pane(self, pane_id: str) -> None:
        self.closed.append(pane_id)


class RecordingGitWorkspace:
    def __init__(
        self,
        clones: tuple[str, ...],
        worktrees: dict[str, tuple[WorktreeInfo, ...]],
        branches: dict[str, tuple[BranchInfo, ...]],
    ) -> None:
        self._clones = clones
        self._worktrees = worktrees
        self._branches = branches
        self.removed_worktrees: list[tuple[str, str]] = []
        self.deleted_branches: list[tuple[str, str]] = []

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
        self.removed_worktrees.append((repo, path))

    def delete_branch(self, repo: str, branch: str) -> None:
        self.deleted_branches.append((repo, branch))


def test_tidy_dry_run_and_apply() -> None:
    policy = WipPolicy(agent_root="/Users/alice/src/agents", max_awaiting_review=4)
    clone = "/Users/alice/src/agents/tau"
    clean_wt = "/Users/alice/src/agents/tau.orphan"
    idle_lane = LaneRecord(
        lane_id="lane-idle",
        task="none",
        repo="tau",
        harness="codex",
        host="host-1",
        state=LaneState.IDLE,
    )
    store = RecordingStore((idle_lane,))
    host = RecordingTerminalHost(
        host="host-1",
        panes=(
            PaneInfo(pane_id="block:orphan", host="host-1", cwd=clean_wt, command="claude"),
            PaneInfo(pane_id="block:stale-shell", host="host-1", cwd=clean_wt, command="zsh"),
            PaneInfo(pane_id="block:live", host="host-1", cwd=clean_wt, command="zsh"),
            PaneInfo(pane_id="block:heredoc", host="host-1", cwd=clean_wt, command="zsh"),
        ),
    )
    git_ws = RecordingGitWorkspace(
        clones=(clone,),
        worktrees={
            clone: (
                WorktreeInfo(
                    path=clean_wt, repo="tau", branch="feat/clean", clean=True, unpushed_count=0
                ),
            )
        },
        branches={
            clone: (
                BranchInfo(repo="tau", branch="feat/clean", unpushed_count=0),
                BranchInfo(repo="tau", branch="feat/unpushed", unpushed_count=2),
            )
        },
    )
    deps = ObserveDeps(
        hosts=(host,),
        git_workspace=git_ws,
        local_host="host-1",
        classify_screen=classify_any_screen,
    )

    # Dry run (default): plans actions (worktree removal before branch deletion), executes nothing
    dry = tidy(store, deps, policy, apply=False)
    assert dry.applied == ()
    assert len(dry.actions) == 5
    kinds = [a.kind for a in dry.actions]
    assert kinds.index(ActionKind.REMOVE_WORKTREE) < kinds.index(ActionKind.DELETE_BRANCH)
    assert git_ws.deleted_branches == []
    assert git_ws.removed_worktrees == []
    assert host.closed == []
    lane_after_dry = store.get_lane("lane-idle")
    assert lane_after_dry is not None and lane_after_dry.state == LaneState.IDLE

    assert "Dry-run plan: 5 action(s)" in format_tidy_text(dry, applied=False)
    dry_json = json.loads(format_tidy_json(dry, applied=False))
    assert dry_json["applied"] is False
    assert len(dry_json["actions"]) == 5

    # --apply: executes the exact plan, never touches unpushed branch
    applied = tidy(store, deps, policy, apply=True)
    assert applied.applied == applied.actions
    assert git_ws.deleted_branches == [(clone, "feat/clean")]
    assert git_ws.removed_worktrees == [(clone, clean_wt)]
    assert host.closed == ["block:orphan"]
    retired = store.get_lane("lane-idle")
    assert retired is not None
    assert retired.state == LaneState.RETIRED
    assert retired.handoff is not None
    assert any(
        a.kind == ActionKind.DELETE_BRANCH and a.target == "tau:feat/clean" for a in applied.applied
    )
