"""Resource-oriented agent-mail actions (`mail.send`, `mail.drain`, `mail.watch`, `mail.hook`)."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta

from tau.contracts.mail import HookCodec, Mailbox, Message, WatchResult
from tau.domain.mail import hook_decision, message_name, sender_of, silent_peers

# A running watch beats every poll; a beat older than this means no listener is armed.
LISTENER_FRESH = timedelta(seconds=10)


def send(box: Mailbox, sender: str, recipient: str, body: str) -> str:
    """Deliver one message atomically; return its name."""
    name = message_name(datetime.now(tz=UTC), sender)
    box.deliver(recipient, name, body)
    return name


def drain(box: Mailbox, agent: str) -> tuple[Message, ...]:
    """Read every unread message, oldest first, moving each to read/."""
    messages: list[Message] = []
    for name in box.unread(agent):
        body = box.take(agent, name)
        if body is not None:  # another reader took it first
            messages.append(Message(name, sender_of(name), body))
    return tuple(messages)


def watch(box: Mailbox, agent: str, *, timeout_s: float, poll_s: float = 2.0) -> WatchResult:
    """Wait for mail, checking the inbox first (level, not edge) and beating each check."""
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


def hook(box: Mailbox, codec: HookCodec, agent: str, raw: str) -> str:
    """Answer one harness hook call: inject unread mail, and gate going idle."""
    call = codec.parse(raw)
    beat = box.heartbeats().get(agent)
    armed = beat is not None and datetime.now(tz=UTC) - beat <= LISTENER_FRESH
    unread = () if call.passthrough else drain(box, agent)
    decision = hook_decision(
        call.event,
        unread,
        listener_armed=armed,
        continuing=call.continuing,
        passthrough=call.passthrough,
    )
    return codec.render(call.event, decision)
