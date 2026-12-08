"""Port for the terminal that hosts an agent's pane (Rex today; any driver tomorrow)."""

from __future__ import annotations

from typing import Protocol


class PaneHost(Protocol):
    """Names this pane and labels it where humans and agents can see."""

    def identity(self) -> str:
        """This pane's endpoint: a lowercase UUID, stable for the pane's life, unique everywhere."""
        ...

    def rename(self, label: str) -> None:
        """Show the endpoint's label on the pane."""
        ...
