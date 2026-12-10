"""The terminal port's contract (TEP-0004): every driver and `FakeTerminal` pass the same checks.

Subclass `TerminalContract` as `Test<Driver>Terminal` with `open()`, a terminal whose pane exists.
"""

from __future__ import annotations

from uuid import UUID

from tau.contracts.terminal import Terminal


class TerminalContract:
    def open(self) -> Terminal:
        raise NotImplementedError

    def test_a_pane_keeps_one_id_through_a_rename(self) -> None:
        terminal = self.open()
        first = terminal.identity()
        terminal.rename("builder")
        assert isinstance(first, UUID)
        assert terminal.identity() == first
