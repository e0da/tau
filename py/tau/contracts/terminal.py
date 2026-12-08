"""Port for the terminal that hosts an agent's pane (Rex today; any driver tomorrow)."""

from __future__ import annotations

from typing import Protocol


class Terminal(Protocol):
    """Names this pane and labels it where humans and agents can see."""

    def identity(self) -> str:
        """This pane's member id (a `member_` TypeID), stable for its life, unique everywhere."""
        ...

    def rename(self, label: str) -> None:
        """Show the member's label on the pane."""
        ...
