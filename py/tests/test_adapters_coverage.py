"""Behavior tests covering remaining uncovered lines in untouched tau.adapters modules."""

from __future__ import annotations

import asyncio
import contextvars
import tempfile
from pathlib import Path

from tau.adapters import env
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
