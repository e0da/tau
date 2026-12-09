"""Behavior tests covering remaining uncovered lines in untouched tau.adapters modules."""

from __future__ import annotations

import asyncio
import contextvars
import subprocess
import tempfile
from pathlib import Path

import pytest

from tau.adapters import env, terminal_rex
from tau.adapters.control_socket import ControlSocketServer


def test_control_socket_start_unlinks_stale_file_and_stop_before_start() -> None:
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="ts-") as td:
        sock = Path(td) / "s.sock"
        sock.write_text("stale", encoding="utf-8")

        async def _run() -> None:
            server = ControlSocketServer(sock, {})
            await server.start()
            assert sock.exists()
            await server.stop()
            assert not sock.exists()

            # Stopping when not started still unlinks a leftover file at socket_path.
            sock.write_text("leftover", encoding="utf-8")
            await server.stop()
            assert not sock.exists()

        asyncio.run(_run())


def test_env_snapshot_without_active_scope_returns_process_env() -> None:
    snap = contextvars.Context().run(env.snapshot)
    assert isinstance(snap, dict)
    assert "PATH" in snap


def test_rex_terminal_rename_invokes_rex_cli(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[list[str], bool, bool, dict[str, str] | None]] = []

    def _fake_run(
        cmd: list[str],
        *,
        check: bool = False,
        env: dict[str, str] | None = None,
        capture_output: bool = False,
    ) -> subprocess.CompletedProcess[bytes]:
        calls.append((cmd, check, capture_output, env))
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    monkeypatch.setattr(terminal_rex.subprocess, "run", _fake_run)
    block = "block:12345678-1234-5678-1234-567812345678"
    with env.scope({"REX_BLOCK": block}):
        terminal_rex.RexTerminal().rename("worker-1")

    assert len(calls) == 1
    cmd, check, capture_output, passed_env = calls[0]
    assert (cmd, check, capture_output) == (
        ["rex", "block", "rename", block, "worker-1"],
        True,
        True,
    )
    assert passed_env is not None
    assert passed_env.get("REX_BLOCK") == block
