"""Typed contract for agent mail: messages, listener results and the mailbox port."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol


@dataclass(frozen=True, slots=True)
class Message:
    """One message: its file name, sender and body."""

    name: str
    sender: str
    body: str


@dataclass(frozen=True, slots=True)
class WatchResult:
    """What a listener saw: mail waiting, or a timeout and any peers gone silent."""

    mail_waiting: bool
    silent_peers: tuple[str, ...] = ()


class Mailbox(Protocol):
    """Port for a mailbox shared by agents."""

    def deliver(self, recipient: str, name: str, body: str) -> None: ...
    def unread(self, agent: str) -> tuple[str, ...]: ...
    def take(self, agent: str, name: str) -> str | None: ...
    def beat(self, agent: str, at: datetime) -> None: ...
    def heartbeats(self) -> dict[str, datetime]: ...
    def agents(self) -> tuple[str, ...]: ...
