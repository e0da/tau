"""Executable pytest-bdd bindings for docs/specs/agent-mail.feature."""
# pyright: reportUntypedFunctionDecorator=false, reportUnknownMemberType=false

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from tau.adapters.journal_outbox import default_outbox_path
from tau.adapters.mail_journal import JournalMailbox
from tau.app import mail
from tau.app.mail import hook as mail_hook
from tau.contracts.mail import WatchResult

REPO_ROOT = Path(__file__).resolve().parents[2]
scenarios(str(REPO_ROOT / "docs" / "specs" / "agent-mail.feature"))


class Ctx:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.read: list[str] = []
        self.watched: WatchResult | None = None
        self.answer: dict[str, Any] = {}


@pytest.fixture
def ctx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Ctx:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("TAU_JOURNAL_URL", raising=False)
    return Ctx(tmp_path / "mail")


@given("an empty mailbox")
def _empty(ctx: Ctx) -> None:
    assert not ctx.root.exists()


@given(parsers.parse("{agent}'s heartbeat is an hour old"))
def _old_heartbeat(ctx: Ctx, agent: str) -> None:
    JournalMailbox(ctx.root).beat(agent, datetime.now(tz=UTC) - timedelta(hours=1))


@when(parsers.parse('{sender} sends "{body}" to {recipient}'))
def _send(ctx: Ctx, sender: str, body: str, recipient: str) -> None:
    mail.send(sender, recipient, body, root=ctx.root)


@when(parsers.parse("{agent} drains its inbox"))
def _drain(ctx: Ctx, agent: str) -> None:
    ctx.read = [m.body for m in mail.drain(agent, root=ctx.root)]


@when(parsers.parse("a message to {agent} is still being written"))
def _partial(ctx: Ctx, agent: str) -> None:
    del ctx, agent
    outbox = default_outbox_path()
    outbox.parent.mkdir(parents=True, exist_ok=True)
    with outbox.open("a", encoding="utf-8") as fh:
        fh.write('{"schema_version":"1.0.0","partial\n')


@when(parsers.parse("{agent} watches its inbox with a {seconds:d} second timeout"))
def _watch(ctx: Ctx, agent: str, seconds: int) -> None:
    ctx.watched = mail.watch(agent, timeout_s=seconds, root=ctx.root, poll_s=0.01)


@then(parsers.parse('{agent} reads "{first}" then "{second}"'))
def _reads(ctx: Ctx, agent: str, first: str, second: str) -> None:
    assert ctx.read == [first, second]


@then(parsers.parse("draining {agent}'s inbox again reads nothing"))
def _drained(ctx: Ctx, agent: str) -> None:
    assert mail.drain(agent, root=ctx.root) == ()


@then(parsers.parse("{agent}'s inbox has no unread mail"))
def _none_unread(ctx: Ctx, agent: str) -> None:
    assert mail.drain(agent, root=ctx.root) == ()


@then("the watch reports mail waiting without timing out")
def _mail_waiting(ctx: Ctx) -> None:
    assert ctx.watched is not None and ctx.watched.mail_waiting


@then("the watch times out")
def _timed_out(ctx: Ctx) -> None:
    assert ctx.watched is not None and not ctx.watched.mail_waiting


@then(parsers.parse("{agent}'s heartbeat is recorded"))
def _heartbeat(ctx: Ctx, agent: str) -> None:
    beat = JournalMailbox(ctx.root).heartbeats()[agent]
    assert datetime.now(tz=UTC) - beat < timedelta(minutes=1)


@then(parsers.parse("the watch raises an alarm for {agent}"))
def _alarm(ctx: Ctx, agent: str) -> None:
    assert ctx.watched is not None and ctx.watched.silent_peers == (agent,)


@given(parsers.parse("{agent}'s heartbeat is still being written"))
def _partial_heartbeat(ctx: Ctx, agent: str) -> None:
    del ctx, agent
    outbox = default_outbox_path()
    outbox.parent.mkdir(parents=True, exist_ok=True)
    with outbox.open("a", encoding="utf-8") as fh:
        fh.write('{"schema_version":"1.0.0","payload":{"event_type":"heartbeat","at":"2026-12\n')


@when(parsers.parse("another reader takes {agent}'s mail first"))
def _race(ctx: Ctx, agent: str) -> None:
    box = JournalMailbox(ctx.root)
    (name,) = box.unread(agent)
    assert box.take(agent, name) == "only once"
    assert box.take(agent, name) is None


@given(parsers.parse("{agent}'s listener is running"))
def _listener(ctx: Ctx, agent: str) -> None:
    mail.watch(agent, timeout_s=0, root=ctx.root, poll_s=0.01)


def _call(ctx: Ctx, event: str, *, continuing: bool = False) -> None:
    raw = json.dumps({"hook_event_name": event, "stop_hook_active": continuing})
    ctx.answer = json.loads(mail_hook.run("claude", "claude", raw, root=ctx.root))


@when("claude's harness calls the steering hook")
def _steer(ctx: Ctx) -> None:
    _call(ctx, "PostToolUse")


@when("claude's harness calls the stop hook")
def _stop(ctx: Ctx) -> None:
    _call(ctx, "Stop")


@when("claude's harness calls the stop hook again while already continuing")
def _stop_again(ctx: Ctx) -> None:
    _call(ctx, "Stop", continuing=True)


@then(parsers.parse('the hook injects "{body}"'))
def _injects(ctx: Ctx, body: str) -> None:
    assert body in ctx.answer["hookSpecificOutput"]["additionalContext"]


@then(parsers.parse('the hook refuses to go idle and injects "{body}"'))
def _refuses_with(ctx: Ctx, body: str) -> None:
    assert ctx.answer["decision"] == "block" and body in ctx.answer["reason"]


@then("the hook refuses to go idle and reminds claude to start its listener")
def _reminds(ctx: Ctx) -> None:
    assert ctx.answer["decision"] == "block" and "tau mail watch" in ctx.answer["reason"]


@then("the hook allows going idle")
def _allows(ctx: Ctx) -> None:
    assert ctx.answer == {}


def _call_agy(
    ctx: Ctx,
    event: str,
    *,
    continuing: bool = False,
    reason: str = "NO_TOOL_CALL",
) -> None:
    payload: dict[str, object] = {
        "hookEventName": event,
        "continuationActive": continuing,
        "terminationReason": reason,
    }
    ctx.answer = json.loads(
        mail_hook.run("gemini", "antigravity", json.dumps(payload), root=ctx.root)
    )


@when("gemini's antigravity harness calls PreInvocation")
def _agy_pre(ctx: Ctx) -> None:
    _call_agy(ctx, "PreInvocation")


@when("gemini's antigravity harness calls Stop")
def _agy_stop(ctx: Ctx) -> None:
    _call_agy(ctx, "Stop")


@when(parsers.parse("gemini's antigravity harness calls Stop with reason {reason}"))
def _agy_stop_reason(ctx: Ctx, reason: str) -> None:
    _call_agy(ctx, "Stop", reason=reason)


@then(parsers.parse('the antigravity hook injects "{body}"'))
def _agy_injects(ctx: Ctx, body: str) -> None:
    steps = ctx.answer["injectSteps"]
    assert isinstance(steps, list) and body in steps[0]["systemMessage"]["systemMessage"]


@then(parsers.parse('the antigravity hook continues with "{body}"'))
def _agy_continues(ctx: Ctx, body: str) -> None:
    assert ctx.answer["decision"] == "continue" and body in str(ctx.answer["reason"])


@then(parsers.re(r'^(?P<agent>\S+) reads "(?P<body>[^"]+)"$'))
def _reads_one(ctx: Ctx, agent: str, body: str) -> None:
    assert ctx.read == [body]
