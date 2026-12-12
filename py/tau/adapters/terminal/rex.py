"""Rex terminal driver: a pane is its Rex block, named by `$REX_BLOCK`."""

from __future__ import annotations

import ipaddress
import json
import re
import socket
from uuid import UUID

from tau.contracts.process import Process
from tau.contracts.terminal import PaneInfo

_BLOCK_RE = re.compile(r"^block:([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$")


class RexTerminal:
    """Terminal backed by Rex: the pane is the block's UUID; rename labels the block."""

    def __init__(self, block: str, process: Process) -> None:
        self._raw = block
        self._process = process

    def _block(self) -> str:
        match = _BLOCK_RE.match(self._raw)
        if match is None:
            raise ValueError(f"REX_BLOCK is not a Rex block id: {self._raw!r}")
        return match.group(1)

    def identity(self) -> UUID:
        return UUID(self._block())

    def rename(self, label: str) -> None:
        self._process.run(["rex", "block", "rename", f"block:{self._block()}", label]).checked()


def normalize_host_id(server: str, local_host: str) -> str:
    """Normalize a Rex server selector into a canonical host id across aliases/FQDNs."""
    cleaned = server.strip().lower()
    if cleaned in {"", "local", "localhost", "127.0.0.1", "::1"}:
        return socket.getfqdn(local_host).strip().lower().rstrip(".")
    host_part = cleaned.split(":", 1)[0].rstrip(".")
    try:
        return str(ipaddress.ip_address(host_part))
    except ValueError:
        return socket.getfqdn(host_part).strip().lower().rstrip(".")


class RexTerminalHost:
    """Fleet-wide TerminalHost backed by `rex -S <server>` (TEP-0346)."""

    def __init__(
        self,
        server: str,
        process: Process,
        *,
        canonical_host: str | None = None,
    ) -> None:
        self._server = server
        self._host = canonical_host or normalize_host_id(server, server)
        self._process = process

    @property
    def host(self) -> str:
        return self._host

    def _prefix(self) -> list[str]:
        if self._server in {"", "local", "localhost"}:
            return ["rex"]
        return ["rex", "-S", self._server]

    def list_panes(self) -> tuple[PaneInfo, ...]:
        out = self._process.run(
            [*self._prefix(), "block", "ls", "--all", "--json", "--short=false"]
        ).checked()
        raw = json.loads(out.stdout.decode() or "[]")
        panes: list[PaneInfo] = []
        for item in raw:
            pane_id = str(item.get("id") or item.get("block_id") or "")
            if not pane_id:
                continue
            panes.append(
                PaneInfo(
                    pane_id=pane_id,
                    host=self._host,
                    cwd=str(item["cwd"]) if item.get("cwd") else None,
                    label=str(item["label"]) if item.get("label") else None,
                    command=str(item["command"]) if item.get("command") else None,
                )
            )
        return tuple(panes)

    def capture(self, pane_id: str, lines: int = 80) -> str:
        out = self._process.run([*self._prefix(), "capture", "-b", pane_id, "--trim"]).checked()
        captured = out.stdout.decode().splitlines()
        return "\n".join(captured[-lines:]) if lines > 0 else ""

    def send(self, pane_id: str, text: str) -> None:
        self._process.run([*self._prefix(), "send", "-b", pane_id, text]).checked()

    def send_key(self, pane_id: str, key: str) -> None:
        self._process.run([*self._prefix(), "send-key", "-b", pane_id, key]).checked()

    def open_pane(self, cmd: tuple[str, ...], cwd: str, label: str) -> str:
        out = self._process.run([*self._prefix(), "run", "--cwd", cwd, "--", *cmd]).checked()
        pane_id = out.stdout.decode().strip()
        if label:
            self._process.run([*self._prefix(), "block", "rename", pane_id, label]).checked()
        return pane_id

    def close_pane(self, pane_id: str) -> None:
        self._process.run([*self._prefix(), "block", "kill", pane_id]).checked()
