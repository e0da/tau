"""The process port on `subprocess`, its one owner (TEP-4)."""

from __future__ import annotations

import io
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import cast

from tau.contracts.process import Exit, ProcessTimeoutError, Running

STOP_S = 5.0


class _Child:
    def __init__(self, proc: subprocess.Popen[bytes]) -> None:
        self._proc = proc

    def stop(self) -> int:
        self._proc.terminate()
        try:
            return self._proc.wait(timeout=STOP_S)
        except subprocess.TimeoutExpired:
            self._proc.kill()
            return self._proc.wait()


class SubprocessProcess:
    """Runs programs in `environment()`, tau's environment as it stands, unless a run gives one."""

    def __init__(self, environment: Callable[[], Mapping[str, str]]) -> None:
        self._environment = environment

    def run(
        self,
        argv: Sequence[str],
        *,
        cwd: Path | None = None,
        env: Mapping[str, str] | None = None,
        stdin: bytes = b"",
        timeout: float | None = None,
    ) -> Exit:
        try:
            done = subprocess.run(
                list(argv),
                cwd=cwd,
                env=dict(self._environment() if env is None else env),
                input=stdin,
                capture_output=True,
                check=False,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise ProcessTimeoutError(tuple(argv), float(timeout or 0.0)) from exc
        return Exit(tuple(argv), done.returncode, done.stdout, done.stderr)

    def tee(self, argv: Sequence[str]) -> Exit:
        chunks: list[bytes] = []
        with subprocess.Popen(
            list(argv),
            env=dict(self._environment()),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        ) as proc:
            stream = cast(io.BufferedReader, proc.stdout)
            while chunk := stream.read1(65536):
                sys.stdout.buffer.write(chunk)
                sys.stdout.buffer.flush()
                chunks.append(chunk)
        return Exit(tuple(argv), proc.returncode, b"".join(chunks), b"")

    def start(self, argv: Sequence[str]) -> Running:
        return _Child(
            subprocess.Popen(
                list(argv),
                env=dict(self._environment()),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        )
