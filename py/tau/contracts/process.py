"""The process port (TEP-4): run another program. The one owner of `subprocess` drives it."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, Self


@dataclass(frozen=True, slots=True)
class Exit:
    """A finished program: its argv, exit status and output."""

    argv: tuple[str, ...]
    status: int
    stdout: bytes
    stderr: bytes

    @property
    def out(self) -> str:
        return self.stdout.decode()

    @property
    def err(self) -> str:
        return self.stderr.decode()

    def checked(self) -> Self:
        """This exit, or `ProcessError` when the program failed."""
        if self.status != 0:
            raise ProcessError(self)
        return self


class ProcessError(Exception):
    """A program exited non-zero."""

    def __init__(self, exit: Exit) -> None:
        stderr = exit.stderr.decode(errors="replace").strip()
        super().__init__(f"{' '.join(exit.argv)} exited {exit.status}: {stderr}")
        self.exit = exit


class ProcessTimeoutError(TimeoutError):
    """A program exceeded its allotted timeout."""

    def __init__(self, argv: tuple[str, ...], timeout: float) -> None:
        super().__init__(f"{' '.join(argv)} timed out after {timeout}s")
        self.argv = argv
        self.timeout = timeout


class Running(Protocol):
    """A program left running: its output is discarded."""

    def stop(self) -> int:
        """End the program, wait for it, and return its exit status: negative for the signal
        that ended it."""
        ...


class Process(Protocol):
    def run(
        self,
        argv: Sequence[str],
        *,
        cwd: Path | None = None,
        env: Mapping[str, str] | None = None,
        stdin: bytes = b"",
        timeout: float | None = None,
    ) -> Exit:
        """Run a program to its exit, capturing its output. `env` replaces the environment."""
        ...

    def tee(self, argv: Sequence[str]) -> Exit:
        """Run a program to its exit, echoing its output as it comes; `stdout` holds both
        streams, merged, and `stderr` is empty."""
        ...

    def start(self, argv: Sequence[str]) -> Running:
        """Start a program and leave it running."""
        ...
