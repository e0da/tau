"""Rex terminal driver: a pane is its Rex block, named by `$REX_BLOCK`."""

from __future__ import annotations

import json
import re
from uuid import UUID

from tau.contracts.process import Process
from tau.contracts.terminal import PaneInfo

_BLOCK_RE = re.compile(r"^block:([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$")


class PaneOpenError(RuntimeError):
    """Raised when opening/labeling a pane fails after the pane was created."""

    def __init__(self, message: str, *, pane_id: str, closed: bool) -> None:
        super().__init__(message)
        self.pane_id = pane_id
        self.closed = closed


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


class RexTerminalHost:
    """Fleet-wide TerminalHost backed by `rex -S <server>` (TEP-0346).

    Resolves the canonical server `host_id` via `rex [-S <server>] whoami --json`
    so any selector (local, alias, Tailscale name, or address) targeting the same
    Rex server yields the exact same host identity.
    """

    def __init__(
        self,
        server: str,
        process: Process,
        *,
        canonical_host: str | None = None,
    ) -> None:
        self._server = server
        self._host: str | None = canonical_host
        self._process = process

    @property
    def host(self) -> str:
        if self._host is None:
            out = self._process.run([*self._prefix(), "whoami", "--json"]).checked()
            data = json.loads(out.stdout.decode() or "{}")
            host_id = str(data.get("host_id") or "").strip()
            if not host_id:
                raise ValueError(f"rex whoami did not return host_id for server {self._server!r}")
            self._host = host_id
        return self._host

    def _prefix(self) -> list[str]:
        if self._server in {"", "local", "localhost"}:
            return ["rex"]
        return ["rex", "-S", self._server]

    def _inspect_process(self, pane_id: str) -> tuple[str | None, str | None]:
        res = self._process.run([*self._prefix(), "block", "call", "-b", pane_id, "process"])
        if res.status != 0:
            return None, None
        data = json.loads(res.stdout.decode() or "{}")
        fg = data.get("foreground")
        if not fg:
            return None, None
        cwd = str(fg["cwd"]) if fg.get("cwd") else None
        cmd = str(fg["name"]) if fg.get("name") else None
        return cwd, cmd

    def list_panes(self) -> tuple[PaneInfo, ...]:
        sessions_out = self._process.run([*self._prefix(), "ls", "--json"]).checked()
        sessions = json.loads(sessions_out.stdout.decode() or "{}").get("sessions", [])
        host_id = self.host
        panes: list[PaneInfo] = []
        for sess in sessions:
            sid = str(sess.get("session_id") or "")
            if not sid:
                continue
            out = self._process.run(
                [*self._prefix(), "block", "ls", "-s", sid, "--json", "--short=false"]
            ).checked()
            blocks = json.loads(out.stdout.decode() or "{}").get("blocks", [])
            for item in blocks:
                pane_id = str(item.get("block_id") or item.get("id") or "")
                flavor = str(item.get("flavor") or "")
                if not pane_id or "terminal" not in flavor:
                    continue
                cwd, cmd = self._inspect_process(pane_id)
                panes.append(
                    PaneInfo(
                        pane_id=pane_id,
                        host=host_id,
                        cwd=cwd,
                        label=str(item["label"]) if item.get("label") else None,
                        command=cmd,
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
            try:
                self._process.run([*self._prefix(), "block", "rename", pane_id, label]).checked()
            except Exception as rename_err:
                closed = False
                try:
                    self.close_pane(pane_id)
                    closed = True
                except Exception:
                    closed = False
                raise PaneOpenError(
                    f"failed to label pane {pane_id}: {rename_err}",
                    pane_id=pane_id,
                    closed=closed,
                ) from rename_err
        return pane_id

    def close_pane(self, pane_id: str) -> None:
        self._process.run([*self._prefix(), "block", "close", pane_id]).checked()
