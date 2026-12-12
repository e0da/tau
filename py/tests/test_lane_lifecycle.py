"""Tests for `tau lane` lifecycle verbs: provision, retire, recycle, control."""

from __future__ import annotations

import json

import pytest

from tau.adapters.harness import ALL_HARNESSES, classify_any_screen
from tau.app.lane import (
    ControlRequest,
    ObserveDeps,
    ProvisionRequest,
    control,
    provision,
    recycle,
    retire,
)
from tau.contracts.git import BranchInfo, WorktreeInfo
from tau.contracts.lane import (
    LaneRecord,
    LaneState,
    ObservedPR,
    ResourceKind,
    ResourceRef,
    WipPolicy,
)
from tau.contracts.terminal import PaneInfo
from tau.domain.lane import RetireRefusedError
from tau.entrypoints.cli import format_lifecycle_json, format_lifecycle_text


class MemStore:
    def __init__(self, initial: tuple[LaneRecord, ...] = ()) -> None:
        self._lanes: dict[str, LaneRecord] = {r.lane_id: r for r in initial}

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


class FakeHost:
    def __init__(self, host: str, screen: str = "") -> None:
        self._host = host
        self._screen = screen
        self.opened: list[tuple[tuple[str, ...], str, str]] = []
        self.closed: list[str] = []
        self.sent: list[tuple[str, str]] = []
        self.keys: list[tuple[str, str]] = []
        self._panes: list[PaneInfo] = []

    @property
    def host(self) -> str:
        return self._host

    def list_panes(self) -> tuple[PaneInfo, ...]:
        return tuple(self._panes)

    def capture(self, pane_id: str, lines: int = 80) -> str:
        del pane_id, lines
        return self._screen

    def send(self, pane_id: str, text: str) -> None:
        self.sent.append((pane_id, text))

    def send_key(self, pane_id: str, key: str) -> None:
        self.keys.append((pane_id, key))

    def open_pane(self, cmd: tuple[str, ...], cwd: str, label: str) -> str:
        self.opened.append((cmd, cwd, label))
        pid = f"block:{len(self.opened)}"
        self._panes.append(
            PaneInfo(pane_id=pid, host=self._host, cwd=cwd, label=label, command=cmd[0])
        )
        return pid

    def close_pane(self, pane_id: str) -> None:
        self.closed.append(pane_id)


class FakeGit:
    def __init__(self) -> None:
        self.added: list[tuple[str, str, str]] = []
        self.removed: list[tuple[str, str]] = []
        self.deleted: list[tuple[str, str]] = []

    def list_clones(self, root: str) -> tuple[str, ...]:
        return (f"{root}/tau",)

    def list_worktrees(self, repo: str) -> tuple[WorktreeInfo, ...]:
        return tuple(
            WorktreeInfo(path=wt, repo="tau", branch=br, clean=True, unpushed_count=0)
            for _r, wt, br in self.added
        )

    def list_branches(self, repo: str) -> tuple[BranchInfo, ...]:
        del repo
        return tuple(
            BranchInfo(repo="tau", branch=br, unpushed_count=0) for _r, _wt, br in self.added
        )

    def add_worktree(self, repo: str, path: str, branch: str, base: str = "origin/main") -> None:
        del base
        self.added.append((repo, path, branch))

    def remove_worktree(self, repo: str, path: str) -> None:
        self.removed.append((repo, path))

    def delete_branch(self, repo: str, branch: str) -> None:
        self.deleted.append((repo, branch))


def test_provision_control_retire_and_recycle() -> None:
    policy = WipPolicy(agent_root="/Users/alice/src/agents", max_awaiting_review=4)
    store = MemStore()
    host = FakeHost("host-1", screen="Do you trust the files in this folder?")
    git_ws = FakeGit()
    deps = ObserveDeps(
        hosts=(host,),
        git_workspace=git_ws,
        local_host="host-1",
        classify_screen=classify_any_screen,
        harnesses=ALL_HARNESSES,
    )

    # Dry-run provision mutates nothing
    req = ProvisionRequest(task="fix bug", repo="tau", harness="claude", name="l1")
    dry = provision(store, deps, policy, req)
    assert dry.applied is False
    assert git_ws.added == []
    assert "Dry-run plan" in format_lifecycle_text(dry)
    assert json.loads(format_lifecycle_json(dry))["verb"] == "provision"

    # REQ-3: path traversal in repo name is refused
    with pytest.raises(ValueError, match="escapes"):
        provision(
            store,
            deps,
            policy,
            ProvisionRequest(task="x", repo="../personal", harness="claude", name="bad"),
        )

    # Apply provision creates worktree, pane, and Bus KV record
    created = provision(store, deps, policy, req, apply=True)
    assert created.applied is True
    assert created.record is not None
    assert store.get_lane("l1") == created.record

    # Control: pause, answer trust prompt, send text (enforcing in-root pane cwd)
    control(store, deps, policy, ControlRequest(lane_id="l1", mode="pause"), apply=True)
    control(store, deps, policy, ControlRequest(lane_id="l1", mode="answer"), apply=True)
    control(
        store, deps, policy, ControlRequest(lane_id="l1", mode="send", text="status"), apply=True
    )
    assert ("block:1", "ctrl+c") in host.keys
    assert ("block:1", "enter") in host.keys
    assert ("block:1", "status") in host.sent

    # REQ-5: retire refused if open PR without --hand-off-to
    lane_with_pr = LaneRecord(
        lane_id="l-pr",
        task="t",
        repo="tau",
        harness="claude",
        host="host-1",
        state=LaneState.ACTIVE,
        resources=(ResourceRef(kind=ResourceKind.PR, id="tau#9"),),
    )
    store.put_lane(lane_with_pr)
    deps_pr = ObserveDeps(
        hosts=(host,),
        git_workspace=git_ws,
        local_host="host-1",
        classify_screen=classify_any_screen,
        prs=(ObservedPR(repo="tau", number=9, branch="b", state="open"),),
        harnesses=ALL_HARNESSES,
    )
    with pytest.raises(RetireRefusedError):
        retire(store, deps_pr, policy, lane_id="l-pr", apply=True)

    # Recycle retires l1 with handoff and provisions l1-r carrying handoff forward
    recycled = recycle(store, deps, policy, lane_id="l1", apply=True)
    assert recycled.applied is True
    assert recycled.lane_id == "l1-r"
    old = store.get_lane("l1")
    assert old is not None and old.state == LaneState.RETIRED and old.handoff is not None
    new_lane = store.get_lane("l1-r")
    assert new_lane is not None and new_lane.handoff == old.handoff
