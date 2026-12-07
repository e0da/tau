"""Async Unix-domain-socket NDJSON control plane adapter for service-archetype apps."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import cast

Handler = Callable[[Mapping[str, object]], Mapping[str, object]]


class ControlSocketServer:
    """Full-duplex NDJSON control socket exposing registered internal API handlers."""

    def __init__(self, socket_path: Path, handlers: Mapping[str, Handler]) -> None:
        self._socket_path = socket_path
        self._handlers = dict(handlers)
        self._server: asyncio.Server | None = None

    async def start(self) -> None:
        if self._socket_path.exists():
            self._socket_path.unlink()
        self._server = await asyncio.start_unix_server(
            self._handle_client, path=str(self._socket_path)
        )

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
        if self._socket_path.exists():
            self._socket_path.unlink()

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            while line := await reader.readline():
                req = cast(dict[str, object], json.loads(line.decode("utf-8")))
                method = str(req["method"])
                raw_params = req.get("params")
                params = cast(dict[str, object], raw_params) if isinstance(raw_params, dict) else {}
                if method not in self._handlers:
                    resp: Mapping[str, object] = {"ok": False, "error": f"unknown method: {method}"}
                else:
                    resp = {"ok": True, "result": dict(self._handlers[method](params))}
                writer.write((json.dumps(resp, sort_keys=True) + "\n").encode("utf-8"))
                await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()


async def send_control_request(
    socket_path: Path, method: str, params: Mapping[str, object] | None = None
) -> dict[str, object]:
    reader, writer = await asyncio.open_unix_connection(str(socket_path))
    try:
        payload = {"method": method, "params": dict(params or {})}
        writer.write((json.dumps(payload, sort_keys=True) + "\n").encode("utf-8"))
        await writer.drain()
        line = await reader.readline()
        return cast(dict[str, object], json.loads(line.decode("utf-8")))
    finally:
        writer.close()
        await writer.wait_closed()
