"""The process contract suite (TEP-0004), run against the subprocess driver and `FakeProcess`."""

import sys

from tau.adapters.process.subprocess import SubprocessProcess
from tau.contracts.process import Exit, Process
from tau.testing.contracts.process import ProcessContract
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


class TestSubprocessProcess(ProcessContract):
    def open(self) -> Process:
        return _as_process(SubprocessProcess())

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


class TestFakeProcess(ProcessContract):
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
