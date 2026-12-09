"""Fake-port unit tests for tau.app.mail (zero filesystem or adapter IO)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Literal

from tau.app import mail
from tau.contracts.mail import HookDecision, HookInput


class FakeMailbox:
    def __init__(self) -> None:
        self.inboxes: dict[str, dict[str, str]] = {}
        self.beats: dict[str, datetime] = {}
        self.drop_on_take: set[str] = set()

    def deliver(self, recipient: str, name: str, body: str) -> None:
        self.inboxes.setdefault(recipient, {})[name] = body

    def unread(self, agent: str) -> tuple[str, ...]:
        return tuple(sorted(self.inboxes.get(agent, ())))

    def take(self, agent: str, name: str) -> str | None:
        if name in self.drop_on_take:
            return None
        return self.inboxes.get(agent, {}).pop(name, None)

    def beat(self, agent: str, at: datetime) -> None:
        self.beats[agent] = at

    def heartbeats(self) -> dict[str, datetime]:
        return dict(self.beats)

    def agents(self) -> tuple[str, ...]:
        return tuple(sorted(set(self.inboxes) | set(self.beats)))


class FakeCodec:
    def __init__(self, parsed: HookInput) -> None:
        self.parsed = parsed
        self.rendered: list[tuple[Literal["pre", "stop"], HookDecision]] = []

    def parse(self, raw: str) -> HookInput:
        return self.parsed

    def render(self, event: Literal["pre", "stop"], decision: HookDecision) -> str:
        self.rendered.append((event, decision))
        return f"{event}:{decision.block_idle}:{decision.inject}"


def test_send_and_drain_skips_raced_take() -> None:
    box = FakeMailbox()
    n1 = mail.send(box, "alice", "bob", "first")
    n2 = mail.send(box, "carol", "bob", "second")
    box.drop_on_take.add(n1)

    msgs = mail.drain(box, "bob")
    assert len(msgs) == 1
    assert msgs[0].name == n2
    assert msgs[0].sender == "carol"
    assert msgs[0].body == "second"


def test_watch_returns_immediately_when_mail_waiting_and_flags_silent_peers() -> None:
    box = FakeMailbox()
    mail.send(box, "alice", "bob", "hi")
    res = mail.watch(box, "bob", timeout_s=0.0, poll_s=0.01)
    assert res.mail_waiting is True
    assert "bob" in box.beats

    box2 = FakeMailbox()
    mail.send(box2, "alice", "carol", "unread")
    box2.beat("carol", datetime.now(tz=UTC) - timedelta(seconds=60))
    res2 = mail.watch(box2, "alice", timeout_s=0.0, poll_s=0.01)
    assert res2.mail_waiting is False
    assert res2.silent_peers == ("carol",)

    res3 = mail.watch(FakeMailbox(), "alice", timeout_s=0.02, poll_s=0.005)
    assert res3.mail_waiting is False


def test_hook_passthrough_and_armed_vs_unarmed() -> None:
    box = FakeMailbox()
    mail.send(box, "alice", "bob", "hello")
    pass_codec = FakeCodec(HookInput(event="pre", continuing=False, passthrough=True))
    out = mail.hook(box, pass_codec, "bob", "{}")
    assert out == "pre:False:"
    assert len(box.unread("bob")) == 1  # passthrough must not drain

    # Fresh beat (9s <= LISTENER_FRESH=10s): armed, stop with no unread does not block idle
    box_fresh = FakeMailbox()
    box_fresh.beat("bob", datetime.now(tz=UTC) - timedelta(seconds=9))
    stop_fresh = FakeCodec(HookInput(event="stop", continuing=False, passthrough=False))
    mail.hook(box_fresh, stop_fresh, "bob", "{}")
    assert stop_fresh.rendered[0][1].block_idle is False

    # Stale beat (11s > LISTENER_FRESH=10s): unarmed, stop blocks idle to warn listener is dead
    box_stale = FakeMailbox()
    box_stale.beat("bob", datetime.now(tz=UTC) - timedelta(seconds=11))
    stop_stale = FakeCodec(HookInput(event="stop", continuing=False, passthrough=False))
    mail.hook(box_stale, stop_stale, "bob", "{}")
    assert stop_stale.rendered[0][1].block_idle is True

    # Unarmed with continuing=True: must NOT block idle (continuing prevents infinite stop loop)
    stop_cont = FakeCodec(HookInput(event="stop", continuing=True, passthrough=False))
    mail.hook(box_stale, stop_cont, "bob", "{}")
    assert stop_cont.rendered[0][1].block_idle is False

    # Armed with unread mail: drains and injects
    box.beat("bob", datetime.now(tz=UTC))
    stop_codec = FakeCodec(HookInput(event="stop", continuing=False, passthrough=False))
    out2 = mail.hook(box, stop_codec, "bob", "{}")
    assert "hello" in out2
    assert box.unread("bob") == ()

    # Unarmed stop with passthrough=True: must NOT block idle (kills passthrough=False)
    box_unarmed = FakeMailbox()
    stop_pass = FakeCodec(HookInput(event="stop", continuing=False, passthrough=True))
    mail.hook(box_unarmed, stop_pass, "bob", "{}")
    assert stop_pass.rendered[0][1].block_idle is False


def test_watch_uses_timeout_s_for_silent_peer_threshold() -> None:
    box = FakeMailbox()
    mail.send(box, "bob", "peer", "ping")
    box.beat("peer", datetime.now(tz=UTC) + timedelta(seconds=0.04))
    res = mail.watch(box, "bob", timeout_s=0.08, poll_s=0.01)
    assert res.mail_waiting is False
    assert res.silent_peers == ()
