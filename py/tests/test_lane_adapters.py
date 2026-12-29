"""Unit tests for lane adapters: RexTerminalHost, CliGitWorkspace, BusLaneStore, Harnesses."""

from __future__ import annotations

import json
import subprocess
from collections.abc import AsyncGenerator, Mapping, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from typing import IO

import pytest

from tau.adapters.config import subprocess_env
from tau.adapters.git.workspace import CliGitWorkspace
from tau.adapters.harness import classify_any_screen
from tau.adapters.harness.antigravity import AntigravityHarness
from tau.adapters.harness.claude import ClaudeHarness
from tau.adapters.harness.codex import CodexHarness
from tau.adapters.lane_store.bus import BusLaneStore
from tau.adapters.terminal.rex import RexTerminalHost
from tau.contracts.harness import ScreenStatus
from tau.contracts.lane import Handoff, LaneRecord, LaneState, ResourceKind, ResourceRef, WaitReason
from tau.contracts.process import Exit, Running


class FakeProcess:
    def __init__(self, responses: dict[tuple[str, ...], str] | None = None) -> None:
        self.calls: list[tuple[str, ...]] = []
        self.responses = responses or {}

    def run(
        self,
        argv: Sequence[str],
        *,
        cwd: Path | None = None,
        env: Mapping[str, str] | None = None,
        stdin: bytes = b"",
        timeout: float | None = None,
    ) -> Exit:
        del cwd, env, stdin, timeout
        key = tuple(argv)
        self.calls.append(key)
        stdout = self.responses.get(key, "").encode()
        return Exit(argv=key, status=0, stdout=stdout, stderr=b"")

    def tee(
        self,
        argv: Sequence[str],
        *,
        cwd: Path | None = None,
        env: Mapping[str, str] | None = None,
        out: IO[bytes] | None = None,
    ) -> Exit:
        del cwd, env, out
        return Exit(argv=tuple(argv), status=0, stdout=b"", stderr=b"")

    def start(
        self,
        argv: Sequence[str],
        *,
        cwd: Path | None = None,
        env: Mapping[str, str] | None = None,
    ) -> Running:
        del argv, cwd, env
        raise NotImplementedError


def test_rex_terminal_host_local_and_remote() -> None:
    proc = FakeProcess(
        {
            ("rex", "-S", "puck", "ls", "--json"): json.dumps(
                {"sessions": [{"session_id": "session:1", "label": "main"}]}
            ),
            (
                "rex",
                "-S",
                "puck",
                "block",
                "ls",
                "-s",
                "session:1",
                "--json",
                "--short=false",
            ): json.dumps(
                {
                    "blocks": [
                        {
                            "block_id": "block:1111",
                            "label": "lane-1",
                            "flavor": "com.superlogical.terminal.shell",
                        },
                        {
                            "block_id": "block:files",
                            "label": "files",
                            "flavor": "com.superlogical.files",
                        },
                        {
                            "block_id": "block:untyped",
                            "label": "other",
                        },
                    ]
                }
            ),
            ("rex", "-S", "puck", "block", "call", "-b", "block:1111", "process"): json.dumps(
                {
                    "foreground": {
                        "name": "claude",
                        "cwd": "/Users/alice/src/agents/tau",
                    }
                }
            ),
            ("rex", "-S", "puck", "capture", "-b", "block:1111", "--trim"): "line1\nline2\nline3\n",
            (
                "rex",
                "-S",
                "puck",
                "run",
                "--cwd",
                "/Users/alice/src/agents/tau",
                "--",
                "echo",
                "hi",
            ): "block:2222\n",
        }
    )
    host = RexTerminalHost("puck", proc, canonical_host="worker.example")
    assert host.host == "worker.example"
    panes = host.list_panes()
    assert len(panes) == 1
    assert panes[0].pane_id == "block:1111"
    assert panes[0].host == "worker.example"
    assert panes[0].cwd == "/Users/alice/src/agents/tau"
    assert panes[0].command == "claude"

    assert host.capture("block:1111", lines=2) == "line2\nline3"
    host.send("block:1111", "hello")
    host.send_key("block:1111", "enter")
    opened = host.open_pane(("echo", "hi"), "/Users/alice/src/agents/tau", "my-lane")
    assert opened == "block:2222"
    host.close_pane("block:2222")

    assert ("rex", "-S", "puck", "send", "-b", "block:1111", "hello") in proc.calls
    assert ("rex", "-S", "puck", "send-key", "-b", "block:1111", "enter") in proc.calls
    assert ("rex", "-S", "puck", "block", "rename", "block:2222", "my-lane") in proc.calls
    assert ("rex", "-S", "puck", "block", "close", "block:2222") in proc.calls

    local_proc = FakeProcess({("rex", "ls", "--json"): json.dumps({"sessions": []})})
    local_host = RexTerminalHost("local", local_proc, canonical_host="my-mac")
    assert local_host.host == "my-mac"
    assert local_host.list_panes() == ()


def test_cli_git_workspace_confined_to_agent_root(tmp_path: Path) -> None:
    agent_root = tmp_path / "agents"
    agent_root.mkdir()
    outside = tmp_path / "personal"
    outside.mkdir()

    clean_env = {k: v for k, v in subprocess_env().items() if not k.startswith("GIT_")}
    repo = agent_root / "demo"
    subprocess.run(
        ["git", "init", "-b", "main", str(repo)], check=True, capture_output=True, env=clean_env
    )
    subprocess.run(
        ["git", "-C", str(repo), "config", "user.email", "a@b.c"],
        check=True,
        capture_output=True,
        env=clean_env,
    )
    subprocess.run(
        ["git", "-C", str(repo), "config", "user.name", "Alice"],
        check=True,
        capture_output=True,
        env=clean_env,
    )
    (repo / "README.md").write_text("hi\n")
    subprocess.run(
        ["git", "-C", str(repo), "add", "README.md"], check=True, capture_output=True, env=clean_env
    )
    subprocess.run(
        ["git", "-C", str(repo), "commit", "-m", "init"],
        check=True,
        capture_output=True,
        env=clean_env,
    )

    from tau.adapters.process.subprocess import SubprocessProcess

    ws = CliGitWorkspace(SubprocessProcess(lambda: clean_env), str(agent_root))
    clones = ws.list_clones(str(agent_root))
    assert clones == (str(repo.resolve()),)

    worktrees = ws.list_worktrees(str(repo))
    assert len(worktrees) == 1
    assert worktrees[0].repo == "demo"
    assert worktrees[0].branch == "main"
    assert worktrees[0].clean is True

    branches = ws.list_branches(str(repo))
    assert len(branches) == 1
    assert branches[0].branch == "main"

    with pytest.raises(ValueError, match="outside configured agent_root"):
        ws.list_worktrees(str(outside))


class FakeBusKV:
    def __init__(self) -> None:
        self._data: dict[str, tuple[bytes, int]] = {}
        self._history: list[tuple[str, bytes, int]] = []
        self._rev = 0

    async def state_get(self, key: str) -> tuple[bytes | None, int]:
        if key not in self._data:
            return None, 0
        return self._data[key]

    async def state_put(self, key: str, value: bytes, revision: int) -> int | None:
        current_rev = self._data[key][1] if key in self._data else 0
        if revision != current_rev:
            return None
        self._rev += 1
        self._data[key] = (value, self._rev)
        self._history.append((key, value, self._rev))
        return self._rev

    async def state_revisions_since(self, after: int) -> tuple[tuple[str, bytes, int], ...]:
        return tuple(item for item in self._history if item[2] > after)


def test_bus_lane_store_roundtrip() -> None:
    kv = FakeBusKV()

    @asynccontextmanager
    async def _factory() -> AsyncGenerator[FakeBusKV]:
        yield kv

    store = BusLaneStore(_factory)  # type: ignore[arg-type]
    assert store.list_lanes() == ()
    assert store.get_lane("lane-1") is None

    rec = LaneRecord(
        lane_id="lane-1",
        task="issue-372",
        repo="tau",
        harness="claude",
        host="puck",
        state=LaneState.WAITING,
        waiting_on=WaitReason.REVIEW,
        resources=(ResourceRef(kind=ResourceKind.PANE, id="block:1", host="puck"),),
        handoff=Handoff(
            lane_id="lane-1", summary="paused", hand_off_to="alice", open_prs=("tau#1",)
        ),
    )
    store.put_lane(rec)
    assert store.create_lane(rec) is False
    assert store.get_lane("lane-1") == rec
    assert store.list_lanes() == (rec,)


def test_harness_classifiers_and_launch_cmds() -> None:
    claude = ClaudeHarness()
    assert claude.build_launch_cmd("fix bug", "/Users/alice/src/agents/tau") == (
        "claude",
        "fix bug",
    )
    assert claude.prompt_answer("trust_prompt") == "enter"
    stuck = classify_any_screen("Do you trust the files in this folder?\n> Yes, proceed")
    assert stuck.status == ScreenStatus.STUCK
    assert stuck.stuck_kind == "trust_prompt"

    codex = CodexHarness()
    assert codex.build_launch_cmd("fix bug", "/Users/alice/src/agents/tau") == ("codex", "fix bug")
    assert codex.classify_screen("Sign in with ChatGPT").stuck_kind == "login"

    agy = AntigravityHarness()
    assert agy.build_launch_cmd("fix bug", "/Users/alice/src/agents/tau") == ("agy", "fix bug")
    assert agy.classify_screen("Please run agy login").stuck_kind == "login"
    assert classify_any_screen("just a shell prompt $").status == ScreenStatus.UNKNOWN


def test_rex_whoami_host_id_and_atomic_claim_conflict() -> None:
    whoami_json = json.dumps({"host_id": "36db4a87-2053-4641-b044-3f6c29fc1412"})
    proc = FakeProcess(
        {
            ("rex", "whoami", "--json"): whoami_json,
            ("rex", "-S", "puck", "whoami", "--json"): whoami_json,
        }
    )
    assert RexTerminalHost("local", proc).host == "36db4a87-2053-4641-b044-3f6c29fc1412"
    assert RexTerminalHost("puck", proc).host == "36db4a87-2053-4641-b044-3f6c29fc1412"

    kv = FakeBusKV()

    @asynccontextmanager
    async def _factory() -> AsyncGenerator[FakeBusKV]:
        yield kv

    store = BusLaneStore(_factory)  # type: ignore[arg-type]
    lane1 = LaneRecord(
        lane_id="lane-a",
        task="t1",
        repo="tau",
        harness="claude",
        host="puck",
        state=LaneState.ACTIVE,
        resources=(ResourceRef(kind=ResourceKind.BRANCH, id="tau:feat/x", host="puck"),),
    )
    lane2 = LaneRecord(
        lane_id="lane-b",
        task="t2",
        repo="tau",
        harness="claude",
        host="puck",
        state=LaneState.ACTIVE,
        resources=(ResourceRef(kind=ResourceKind.BRANCH, id="tau:feat/x", host="puck"),),
    )
    assert store.create_lane(lane1) is True
    assert store.create_lane(lane2) is False
    with pytest.raises(ValueError, match="already owned"):
        store.put_lane(lane2)
    assert store.list_lanes() == (lane1,)
