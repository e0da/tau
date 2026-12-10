"""The terminal conformance suite (TEP-0004), run against the Rex driver and `FakeTerminal`."""

from uuid import UUID

from tau.adapters.terminal.rex import RexTerminal
from tau.contracts.process import Exit
from tau.contracts.terminal import Terminal
from tau.testing.conformance.terminal import TerminalConformance
from tau.testing.fakes.process import FakeProcess
from tau.testing.fakes.terminal import FakeTerminal

BLOCK = "01a253ed-aa52-7e25-bc07-1cfcc564b4a1"


def _as_terminal(driver: RexTerminal | FakeTerminal) -> Terminal:
    return driver


class TestRexTerminal(TerminalConformance):
    def open(self) -> Terminal:
        rex = FakeProcess({"rex": lambda call: Exit(call.argv, 0, b"", b"")})
        return _as_terminal(RexTerminal(f"block:{BLOCK}", rex))


class TestFakeTerminal(TerminalConformance):
    def open(self) -> Terminal:
        return _as_terminal(FakeTerminal(UUID(BLOCK)))


def test_the_fake_records_each_label() -> None:
    fake = FakeTerminal(UUID(BLOCK))
    fake.rename("a")
    fake.rename("b")
    assert fake.labels == ["a", "b"]
