"""Hypothesis stateful check of the tau mail implementation against model-0006's invariants."""
# pyright: reportUntypedFunctionDecorator=false, reportUnknownMemberType=false

from __future__ import annotations

import json
import re
import tempfile
from pathlib import Path

import pytest
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, precondition, rule

from tau.adapters.mail_journal import JournalMailbox
from tau.app import mail
from tau.app.mail import hook as mail_hook


class AgentMail(RuleBasedStateMachine):
    """Claude works, steered by its hook, while Gemini sends; Claude may try to go idle."""

    def __init__(self) -> None:
        super().__init__()
        self.root = Path(tempfile.mkdtemp()) / "mail"
        self._mp = pytest.MonkeyPatch()
        self._mp.setenv("HOME", str(self.root))
        self._mp.delenv("TAU_JOURNAL_URL", raising=False)
        self.busy = True
        self.sent: list[str] = []
        self.seen: list[str] = []
        self.idle_with_unread = False

    def teardown(self) -> None:
        self._mp.undo()

    def _hook(self, event: str, *, continuing: bool = False) -> dict[str, object]:
        raw = json.dumps({"hook_event_name": event, "stop_hook_active": continuing})
        return json.loads(mail_hook.run("claude", "claude", raw, root=self.root))

    def _unread(self) -> tuple[str, ...]:
        return JournalMailbox(self.root).unread("claude")

    def _record(self, text: object) -> None:
        self.seen.extend(re.findall(r"\[agent mail (\S+) from ", str(text)))

    @rule(body=st.text(alphabet="abcdef", min_size=4, max_size=8))
    def gemini_sends(self, body: str) -> None:
        self.sent.append(body)
        mail.send("gemini", "claude", body, root=self.root)

    @precondition(lambda self: self.busy)
    @rule()
    def tool_step(self) -> None:
        """Steering: after a tool step's hook, no mail is left unread."""
        answer = self._hook("PostToolUse")
        self._record(answer)
        assert not self._unread()

    @precondition(lambda self: self.busy)
    @rule(listener=st.booleans(), continuing=st.booleans())
    def try_to_idle(self, listener: bool, continuing: bool) -> None:
        """Lost-wakeup freedom: a stop that is allowed leaves no unread mail behind."""
        if listener:
            mail.watch("claude", timeout_s=0, root=self.root, poll_s=0.01)
        answer = self._hook("Stop", continuing=continuing)
        self._record(answer)
        if answer == {}:
            self.idle_with_unread = bool(self._unread())
            self.busy = False

    @precondition(lambda self: not self.busy)
    @rule()
    def listener_wakes(self) -> None:
        self.busy = True

    @invariant()
    def never_idle_with_unread_mail(self) -> None:
        assert not self.idle_with_unread

    @invariant()
    def no_mail_is_filed_unseen(self) -> None:
        """Every message moved to read/ reached Claude's context: none dropped."""
        filed = list(JournalMailbox(self.root).taken("claude"))
        assert sorted(filed) == sorted(self.seen)


AgentMail.TestCase.settings = settings(max_examples=50, stateful_step_count=20, deadline=None)
TestAgentMail = AgentMail.TestCase


class AntigravityAgentMail(AgentMail):
    """Same model-0006 invariants verified through the Antigravity CLI hook codec."""

    def _hook(self, event: str, *, continuing: bool = False) -> dict[str, object]:
        agy_event = "Stop" if event == "Stop" else "PreInvocation"
        raw = json.dumps(
            {
                "hookEventName": agy_event,
                "continuationActive": continuing,
                "terminationReason": "NO_TOOL_CALL",
            }
        )
        return json.loads(mail_hook.run("claude", "antigravity", raw, root=self.root))


AntigravityAgentMail.TestCase.settings = settings(
    max_examples=50, stateful_step_count=20, deadline=None
)
TestAntigravityAgentMail = AntigravityAgentMail.TestCase
