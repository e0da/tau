"""Port for the terminal that hosts an agent's pane (Rex today; any driver tomorrow)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol
from uuid import UUID


@dataclass(frozen=True, slots=True)
class PaneInfo:
    """One terminal pane observed on a host."""

    pane_id: str
    host: str
    cwd: str | None = None
    label: str | None = None
    command: str | None = None


class Terminal(Protocol):
    """Names this pane and labels it where humans and agents can see."""

    def identity(self) -> UUID:
        """This pane's id: stable for its life, unique everywhere."""
        ...

    def rename(self, label: str) -> None:
        """Show the member's label on the pane."""
        ...


class TerminalHost(Protocol):
    """Fleet-wide terminal host port (TEP-0346): observe and control panes on a host."""

    @property
    def host(self) -> str:
        """Host name this terminal adapter targets (e.g. local or remote via `rex -S <host>`)."""
        ...

    def list_panes(self) -> tuple[PaneInfo, ...]:
        """List all panes currently open on this host."""
        ...

    def capture(self, pane_id: str, lines: int = 80) -> str:
        """Capture the last `lines` of terminal output from `pane_id`."""
        ...

    def send(self, pane_id: str, text: str) -> None:
        """Send literal text to `pane_id`."""
        ...

    def send_key(self, pane_id: str, key: str) -> None:
        """Send a named key (e.g. Enter, C-c) to `pane_id`."""
        ...

    def open_pane(self, cmd: tuple[str, ...], cwd: str, label: str) -> str:
        """Open a new pane running `cmd` in `cwd` with `label`; return its pane id."""
        ...

    def close_pane(self, pane_id: str) -> None:
        """Close `pane_id`."""
        ...
