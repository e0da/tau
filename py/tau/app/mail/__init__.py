"""Resource-oriented agent-mail actions (`mail.send`, `mail.drain`, `mail.watch`)."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from tau.adapters.config import config
from tau.adapters.mail_antigravity import AntigravityCodec
from tau.adapters.mail_claude import ClaudeCodec
from tau.adapters.mail_journal import JournalMailbox
from tau.contracts.mail import Harness, MailStore, Message, WatchResult
from tau.contracts.pr import Pulls, WipCapError
from tau.domain.mail import hook_decision as hook_decision
from tau.domain.mail import message_name, sender_of, silent_peers
from tau.domain.pr_state import wip_status

# A running watch beats every poll; a beat older than this means no listener is armed.
LISTENER_FRESH = timedelta(seconds=10)
CODECS: dict[str, Harness] = {
    "antigravity": AntigravityCodec(),
    "claude": ClaudeCodec(),
}


def get(root: Path | None = None) -> MailStore:
    """The mailbox: every agent's inbox, under `root` or tau's data directory."""
    return JournalMailbox(root if root is not None else config.get("paths.data_dir") / "mail")


def send(
    sender: str,
    recipient: str,
    body: str,
    *,
    root: Path | None = None,
    kind: str | None = None,
    pulls: Pulls | None = None,
) -> str:
    """Deliver one message atomically; refuse task dispatch while repo WIP is at cap."""
    if kind == "task":
        if pulls is None:
            raise ValueError("pulls port is required when dispatching a task")
        status = wip_status(pulls.open_prs(), cap=config.get("pr.wip_cap"))
        if status.capped:
            raise WipCapError(status.message("dispatching a task"))
    name = message_name(datetime.now(tz=UTC), sender)
    get(root).deliver(recipient, name, body)
    return name


def drain(agent: str, *, root: Path | None = None) -> tuple[Message, ...]:
    """Read every unread message, oldest first, moving each to read/."""
    box = get(root)
    messages: list[Message] = []
    for name in box.unread(agent):
        body = box.take(agent, name)
        if body is not None:  # another reader took it first
            messages.append(Message(name, sender_of(name), body))
    return tuple(messages)


def watch(
    agent: str, *, timeout_s: float, root: Path | None = None, poll_s: float = 2.0
) -> WatchResult:
    """Wait for mail, checking the inbox first (level, not edge) and beating each check."""
    box = get(root)
    deadline = time.monotonic() + timeout_s
    while True:
        box.beat(agent, datetime.now(tz=UTC))
        if box.unread(agent):
            return WatchResult(mail_waiting=True)
        if time.monotonic() >= deadline:
            break
        time.sleep(poll_s)
    peers = {peer: len(box.unread(peer)) for peer in box.agents() if peer != agent}
    stale = silent_peers(
        datetime.now(tz=UTC), timedelta(seconds=timeout_s), box.heartbeats(), peers
    )
    return WatchResult(mail_waiting=False, silent_peers=stale)
