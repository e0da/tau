"""The process conformance suite (TEP-4), run against the subprocess driver and `FakeProcess`."""

import os
import sys

import pytest

from tau import composition
from tau.adapters import env
from tau.adapters.config import subprocess_env
from tau.adapters.process.subprocess import SubprocessProcess
from tau.contracts.process import Exit, Process, ProcessError
from tau.testing.conformance.process import ProcessConformance
from tau.testing.fakes.process import Call, FakeProcess, Program

SCRIPTS = {
    "stdin": "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())",
    "cwd": "import os; print(os.getcwd(), end='')",
    "env": "import os, sys; print(os.environ.get(sys.argv[1], ''), end='')",
    "fail": "import sys; sys.stderr.write('boom\\n'); sys.exit(3)",
    "both": "import sys; print('out', flush=True); sys.stderr.write('err\\n')",
    "sleep": "import time; time.sleep(60)",
}


def _as_process(driver: SubprocessProcess | FakeProcess) -> Process:
    return driver


class TestSubprocessProcess(ProcessConformance):
    def open(self) -> Process:
        return _as_process(SubprocessProcess(subprocess_env))

    def program(self, name: str, *args: str) -> list[str]:
        return [sys.executable, "-c", SCRIPTS[name], *args]


def _env(call: Call) -> Exit:
    value = (call.env or {}).get(call.argv[1], "")
    return Exit(call.argv, 0, value.encode(), b"")


PROGRAMS: dict[str, Program] = {
    "stdin": lambda call: Exit(call.argv, 0, call.stdin, b""),
    "cwd": lambda call: Exit(call.argv, 0, str(call.cwd).encode(), b""),
    "env": _env,
    "fail": lambda call: Exit(call.argv, 3, b"", b"boom\n"),
    "both": lambda call: Exit(call.argv, 0, b"out\n", b"err\n"),
    "sleep": lambda call: Exit(call.argv, 0, b"", b""),
}


class TestFakeProcess(ProcessConformance):
    def open(self) -> Process:
        return _as_process(FakeProcess(PROGRAMS))

    def program(self, name: str, *args: str) -> list[str]:
        return [name, *args]


def test_the_fake_records_each_call_and_what_it_left_running() -> None:
    fake = FakeProcess(PROGRAMS)
    fake.run(["stdin"], stdin=b"x")
    running = fake.start(["sleep"])
    assert [call.argv for call in fake.calls] == [("stdin",), ("sleep",)]
    assert fake.running == [running]
    running.stop()
    assert fake.running == []


def test_the_driver_passes_on_its_environment_when_given_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TAU_PROBE", "inherited")
    argv = [sys.executable, "-c", SCRIPTS["env"], "TAU_PROBE"]
    assert SubprocessProcess(subprocess_env).run(argv).out == "inherited"


def test_the_driver_never_hands_its_own_stdin_to_a_program() -> None:
    read, write = os.pipe()
    os.write(write, b"tau's own stdin")
    os.close(write)
    saved = os.dup(0)
    os.dup2(read, 0)
    try:
        done = SubprocessProcess(subprocess_env).run([sys.executable, "-c", SCRIPTS["stdin"]])
    finally:
        os.dup2(saved, 0)
        os.close(saved)
        os.close(read)
    assert done.stdout == b""


def test_a_process_error_reads_any_stderr() -> None:
    error = ProcessError(Exit(("tool",), 1, b"", b"bad \xff byte\n"))
    assert str(error) == "tool exited 1: bad \ufffd byte"


def test_a_scoped_environment_reaches_programs_the_composition_root_runs() -> None:
    argv = [sys.executable, "-c", SCRIPTS["env"], "TAU_PROBE"]
    with env.scope({"TAU_PROBE": "scoped"}):
        assert composition.process().run(argv).out == "scoped"


def test_run_raises_process_timeout_error_when_program_exceeds_timeout() -> None:
    from tau.contracts.process import ProcessTimeoutError

    argv = [sys.executable, "-c", SCRIPTS["sleep"]]
    with pytest.raises(ProcessTimeoutError) as exc_info:
        SubprocessProcess(subprocess_env).run(argv, timeout=0.05)
    assert exc_info.value.argv == tuple(argv)
    assert exc_info.value.timeout == 0.05


def test_fake_process_records_timeout_on_call() -> None:
    fake = FakeProcess(PROGRAMS)
    fake.run(["stdin"], stdin=b"x", timeout=2.5)
    assert fake.calls[-1].timeout == 2.5
