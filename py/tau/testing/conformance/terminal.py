"""The terminal port's conformance suite (TEP-0004): every driver and `FakeTerminal` must pass it.

Subclass `TerminalConformance` as `Test<Driver>Terminal`; `open()` returns a terminal with a pane.
"""

from __future__ import annotations

from uuid import UUID

from tau.contracts.terminal import Terminal


class TerminalConformance:
    def open(self) -> Terminal:
        raise NotImplementedError

    def test_a_pane_keeps_one_id_through_a_rename(self) -> None:
        terminal = self.open()
        first = terminal.identity()
        terminal.rename("builder")
        assert isinstance(first, UUID)
        assert terminal.identity() == first
