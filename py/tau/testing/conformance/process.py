"""The process port's conformance suite (TEP-0004): every driver and `FakeProcess` must pass it.

Subclass `ProcessConformance` as `Test<Driver>Process` with `open()`, a process port, and
`program(name, *args)`, the argv of one of the suite's programs:

- `stdin`: writes its stdin to stdout;
- `cwd`: writes its working directory;
- `env NAME`: writes the variable, or nothing when it is unset;
- `fail`: writes `boom` and a newline to stderr and exits 3;
- `both`: writes `out` and a newline to stdout, then `err` and a newline to stderr;
- `sleep`: runs until stopped.
"""

from __future__ import annotations

import io
import signal
import tempfile
import time
from contextlib import redirect_stdout
from pathlib import Path

from tau.contracts.process import Exit, Process, ProcessError

STOP_S = 10.0
FAIL_STATUS = 3  # what the suite's `fail` program exits with


class ProcessConformance:
    def open(self) -> Process:
        raise NotImplementedError

    def program(self, name: str, *args: str) -> list[str]:
        raise NotImplementedError

    def test_run_returns_the_argv_status_and_output(self) -> None:
        argv = self.program("stdin")
        assert self.open().run(argv, stdin=b"hello") == Exit(tuple(argv), 0, b"hello", b"")

    def test_run_keeps_stdout_and_stderr_apart(self) -> None:
        done = self.open().run(self.program("both"))
        assert (done.out, done.err) == ("out\n", "err\n")

    def test_run_reports_failure_without_raising(self) -> None:
        done = self.open().run(self.program("fail"))
        assert (done.status, done.err) == (FAIL_STATUS, "boom\n")

    def test_checked_raises_on_failure_and_passes_success_through(self) -> None:
        process = self.open()
        done = process.run(self.program("stdin"), stdin=b"x")
        assert done.checked() is done
        failed = process.run(self.program("fail"))
        try:
            failed.checked()
        except ProcessError as error:
            assert error.exit is failed
        else:
            raise AssertionError("a failed exit passed checked()")

    def test_run_starts_in_the_given_directory(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            done = self.open().run(self.program("cwd"), cwd=Path(directory))
            assert Path(done.out).resolve() == Path(directory).resolve()

    def test_run_replaces_the_environment(self) -> None:
        process = self.open()
        given = process.run(self.program("env", "TAU_PROBE"), env={"TAU_PROBE": "set"})
        assert given.out == "set"
        assert process.run(self.program("env", "HOME"), env={"TAU_PROBE": "set"}).out == ""

    def test_run_gives_an_empty_stdin_by_default(self) -> None:
        assert self.open().run(self.program("stdin")).stdout == b""

    def test_a_missing_program_raises_file_not_found(self) -> None:
        process = self.open()
        missing = ["tau-no-such-program"]
        for start in (process.run, process.tee, process.start):
            try:
                start(missing)
            except FileNotFoundError:
                continue
            raise AssertionError(f"{start.__name__} ran a missing program")

    def test_tee_echoes_both_streams_merged_and_captures_them(self) -> None:
        echoed = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
        with redirect_stdout(echoed):
            done = self.open().tee(self.program("both"))
        echoed.flush()
        buffer = echoed.buffer
        assert isinstance(buffer, io.BytesIO)
        assert (done.status, done.stdout, done.stderr) == (0, b"out\nerr\n", b"")
        assert buffer.getvalue() == b"out\nerr\n"

    def test_tee_reports_failure(self) -> None:
        with redirect_stdout(io.TextIOWrapper(io.BytesIO(), encoding="utf-8")):
            done = self.open().tee(self.program("fail"))
        assert (done.status, done.stdout, done.stderr) == (FAIL_STATUS, b"boom\n", b"")

    def test_a_started_program_runs_until_stopped_once_however_often_stopped(self) -> None:
        running = self.open().start(self.program("sleep"))
        began = time.monotonic()
        assert running.stop() == -signal.SIGTERM
        assert time.monotonic() - began < STOP_S
        assert running.stop() == -signal.SIGTERM
