"""File-system mailbox: atomic delivery, drain to read/, heartbeat files."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path


class FsMailbox:
    """A mailbox rooted at a directory: to-<agent>/, read/, heartbeat/."""

    def __init__(self, root: Path) -> None:
        self._root = root

    def _inbox(self, agent: str) -> Path:
        return self._root / f"to-{agent}"

    def deliver(self, recipient: str, name: str, body: str) -> None:
        inbox = self._inbox(recipient)
        inbox.mkdir(parents=True, exist_ok=True)
        tmp = inbox / f".{name}.tmp"
        tmp.write_text(body, encoding="utf-8")
        tmp.rename(inbox / name)  # atomic: a reader sees the whole file or none

    def unread(self, agent: str) -> tuple[str, ...]:
        inbox = self._inbox(agent)
        if not inbox.is_dir():
            return ()
        return tuple(sorted(p.name for p in inbox.glob("*.md") if not p.name.startswith(".")))

    def take(self, agent: str, name: str) -> str:
        source = self._inbox(agent) / name
        body = source.read_text(encoding="utf-8")
        read = self._root / "read"
        read.mkdir(parents=True, exist_ok=True)
        source.rename(read / name)
        return body

    def beat(self, agent: str, at: datetime) -> None:
        beats = self._root / "heartbeat"
        beats.mkdir(parents=True, exist_ok=True)
        (beats / agent).write_text(at.isoformat(), encoding="utf-8")

    def heartbeats(self) -> dict[str, datetime]:
        beats = self._root / "heartbeat"
        if not beats.is_dir():
            return {}
        return {
            p.name: datetime.fromisoformat(p.read_text(encoding="utf-8")) for p in beats.iterdir()
        }

    def agents(self) -> tuple[str, ...]:
        """Every agent with an inbox."""
        return tuple(sorted(p.name.removeprefix("to-") for p in self._root.glob("to-*")))
