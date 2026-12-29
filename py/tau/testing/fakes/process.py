"""A process port that runs no programs: each argv[0] names a Python function (TEP-4)."""

from __future__ import annotations

import signal
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from tau.contracts.process import Exit


@dataclass(frozen=True, slots=True)
class Call:
    """One program the fake was asked to run."""

    argv: tuple[str, ...]
    cwd: Path | None
    env: Mapping[str, str] | None
    stdin: bytes
    timeout: float | None = None


Program = Callable[[Call], Exit]


@dataclass(eq=False)
class FakeRunning:
    owner: FakeProcess

    def stop(self) -> int:
        if self in self.owner.running:
            self.owner.running.remove(self)
        return -signal.SIGTERM


@dataclass
class FakeProcess:
    """Runs `programs[argv[0]]`; a name it lacks is a missing program, as on a real system."""

    programs: Mapping[str, Program]
    calls: list[Call] = field(default_factory=list)
    running: list[FakeRunning] = field(default_factory=list)

    def run(
        self,
        argv: Sequence[str],
        *,
        cwd: Path | None = None,
        env: Mapping[str, str] | None = None,
        stdin: bytes = b"",
        timeout: float | None = None,
    ) -> Exit:
        call = Call(tuple(argv), cwd, env, stdin, timeout)
        self.calls.append(call)
        if call.argv[0] not in self.programs:
            raise FileNotFoundError(call.argv[0])
        return self.programs[call.argv[0]](call)

    def tee(self, argv: Sequence[str]) -> Exit:
        done = self.run(argv)
        merged = done.stdout + done.stderr
        sys.stdout.buffer.write(merged)
        return Exit(done.argv, done.status, merged, b"")

    def start(self, argv: Sequence[str]) -> FakeRunning:
        self.run(argv)
        running = FakeRunning(self)
        self.running.append(running)
        return running
