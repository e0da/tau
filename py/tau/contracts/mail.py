"""Typed contract for agent mail: messages, listener results and the mailbox port."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol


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


class MailStore(Protocol):
    """Port for a mailbox shared by agents."""

    def deliver(self, recipient: str, name: str, body: str) -> None: ...
    def unread(self, agent: str) -> tuple[str, ...]: ...
    def take(self, agent: str, name: str) -> str | None: ...
    def beat(self, agent: str, at: datetime) -> None: ...
    def heartbeats(self) -> dict[str, datetime]: ...
    def agents(self) -> tuple[str, ...]: ...


@dataclass(frozen=True, slots=True)
class HookDecision:
    """A harness hook's answer: mail to inject, and whether to refuse going idle."""

    inject: str = ""
    block_idle: bool = False


@dataclass(frozen=True, slots=True)
class HookInput:
    """A harness hook call, normalized: steer ("pre") or about to idle ("stop")."""

    event: Literal["pre", "stop"]
    continuing: bool
    passthrough: bool = False


class Harness(Protocol):
    """Port: translate one harness's hook JSON to and from the normalized form."""

    def parse(self, raw: str) -> HookInput: ...
    def render(self, event: Literal["pre", "stop"], decision: HookDecision) -> str: ...
