"""Tests for pure test duration budgeting/stats and the reusable tau.testing.plugin."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from tau.domain.test_durations import (
    DurationRecord,
    build_jsonl_records,
    evaluate_durations,
    format_jsonl_lines,
    format_stats_table,
    format_terminal_lines,
    parse_budget,
    parse_positive_int,
    summarize_jsonl_stats,
)


def test_parse_budget_opt_in_and_validation() -> None:
    assert parse_budget(None) is None
    assert parse_budget("") is None
    assert parse_budget("   ") is None
    assert parse_budget("2.5") == 2.5

    for bad in ("0", "-1", "nan", "inf", "abc"):
        with pytest.raises(ValueError):
            parse_budget(bad)


def test_parse_positive_int_defaults_and_validation() -> None:
    assert parse_positive_int(None, default=10) == 10
    assert parse_positive_int("", default=10) == 10
    assert parse_positive_int("5", default=10) == 5

    for bad in ("0", "-3", "nope"):
        with pytest.raises(ValueError):
            parse_positive_int(bad, default=10)


def test_evaluate_durations_orders_slowest_and_flags_over_budget() -> None:
    durations = {
        "tests/test_b.py::test_two": 1.25,
        "tests/test_a.py::test_one": 1.25,
        "tests/test_c.py::test_slow": 4.5,
        "tests/test_d.py::test_fast": 0.1,
    }
    report = evaluate_durations(durations, budget_seconds=2.0, shown=2)
    assert report.slowest == (
        ("tests/test_c.py::test_slow", 4.5),
        ("tests/test_a.py::test_one", 1.25),
    )
    assert report.over_budget == (("tests/test_c.py::test_slow", 4.5),)
    assert report.budget_seconds == 2.0

    no_budget = evaluate_durations(durations, budget_seconds=None, shown=2)
    assert no_budget.over_budget == ()


def test_jsonl_records_and_terminal_lines_formatting() -> None:
    records = build_jsonl_records(
        {"t::b": 0.1234, "t::a": 2.5},
        {"t::a"},
        run_id="run123",
        recorded_at="2026-01-01T00:00:00+00:00",
    )
    assert records == (
        DurationRecord("run123", "2026-01-01T00:00:00+00:00", "t::a", 2.5, "failed"),
        DurationRecord("run123", "2026-01-01T00:00:00+00:00", "t::b", 0.123, "passed"),
    )
    lines = format_jsonl_lines(records)
    assert [json.loads(line) for line in lines] == [
        {
            "run": "run123",
            "at": "2026-01-01T00:00:00+00:00",
            "test": "t::a",
            "seconds": 2.5,
            "outcome": "failed",
        },
        {
            "run": "run123",
            "at": "2026-01-01T00:00:00+00:00",
            "test": "t::b",
            "seconds": 0.123,
            "outcome": "passed",
        },
    ]

    report = evaluate_durations({"t::a": 2.5, "t::b": 0.123}, budget_seconds=1.0, shown=5)
    rendered = format_terminal_lines(report)
    assert rendered == (
        ("   2.50s t::a", False),
        ("   0.12s t::b", False),
        ("t::a took 2.50s, over the 1s budget per test", True),
    )


def test_summarize_jsonl_stats_ranks_by_median_over_recent_runs() -> None:
    raw_lines = [
        json.dumps(
            {
                "run": "r1",
                "at": "2026-01-01T00:00:00Z",
                "test": "t::old",
                "seconds": 99.0,
                "outcome": "passed",
            }
        ),
        "",
        json.dumps(
            {
                "run": "r2",
                "at": "2026-01-02T00:00:00Z",
                "test": "t::a",
                "seconds": 1.0,
                "outcome": "passed",
            }
        ),
        json.dumps(
            {
                "run": "r2",
                "at": "2026-01-02T00:00:00Z",
                "test": "t::b",
                "seconds": 3.0,
                "outcome": "passed",
            }
        ),
        json.dumps(
            {
                "run": "r3",
                "at": "2026-01-03T00:00:00Z",
                "test": "t::a",
                "seconds": 5.0,
                "outcome": "passed",
            }
        ),
        json.dumps(
            {
                "run": "r3",
                "at": "2026-01-03T00:00:00Z",
                "test": "t::b",
                "seconds": 2.0,
                "outcome": "passed",
            }
        ),
    ]
    total_runs, stats = summarize_jsonl_stats(raw_lines, max_runs=2, limit=10)
    assert total_runs == 3
    assert [s.test for s in stats] == ["t::a", "t::b"]
    assert stats[0].median_seconds == 3.0
    assert stats[0].max_seconds == 5.0
    assert stats[0].last_seconds == 5.0
    assert stats[0].runs == 2

    table = format_stats_table(total_runs, stats, max_runs=2)
    assert "slowest tests over the last 2 runs (3 runs in the log)" in table
    assert "t::a" in table


def _run_pytest_with_plugin(
    tmp_path: Path,
    *,
    env_overrides: dict[str, str] | None = None,
    extra_args: list[str] | None = None,
) -> subprocess.CompletedProcess[str]:
    test_file = tmp_path / "test_sample.py"
    if not test_file.exists():
        test_file.write_text(
            "from pathlib import Path\n\n"
            "def test_ok(tmp_path: Path) -> None:\n"
            "    (tmp_path / 'marker.txt').write_text(str(tmp_path))\n"
            "    print()\n    print(f'BASETEMP={tmp_path}')\n",
            encoding="utf-8",
        )
    from tau.adapters.config import subprocess_env

    env = subprocess_env(env_overrides)
    for key in (
        "TAU_TEST_BUDGET",
        "TAU_TEST_LOG",
        "TAU_TEST_SLOWEST",
        "TAU_ISOLATED_BASETEMP",
        "TAU_NO_SLEEP",
    ):
        if env_overrides is None or key not in env_overrides:
            env.pop(key, None)
    argv = [
        sys.executable,
        "-m",
        "pytest",
        "-p",
        "tau.testing.plugin",
        "-s",
        "-o",
        "addopts=",
        *(extra_args or []),
        str(test_file),
    ]
    return subprocess.run(argv, cwd=tmp_path, env=env, capture_output=True, text=True, check=False)


def test_plugin_isolates_basetemp_and_cleans_up(tmp_path: Path) -> None:
    done = _run_pytest_with_plugin(tmp_path)
    assert done.returncode == 0, done.stdout + done.stderr
    marker_lines = [line for line in done.stdout.splitlines() if line.startswith("BASETEMP=")]
    assert len(marker_lines) == 1
    used_tmp = Path(marker_lines[0].removeprefix("BASETEMP="))
    assert any(part.startswith("tau-pytest-") for part in used_tmp.parts)
    assert not used_tmp.exists()


def test_plugin_respects_explicit_basetemp(tmp_path: Path) -> None:
    custom = tmp_path / "custom-base"
    done = _run_pytest_with_plugin(tmp_path, extra_args=[f"--basetemp={custom}"])
    assert done.returncode == 0, done.stdout + done.stderr
    assert str(custom) in done.stdout


def test_plugin_logs_jsonl_and_enforces_opt_in_budget(tmp_path: Path) -> None:
    log_file = tmp_path / "logs" / "durations.jsonl"
    passed = _run_pytest_with_plugin(
        tmp_path,
        env_overrides={"TAU_TEST_LOG": str(log_file), "TAU_TEST_BUDGET": "60"},
    )
    assert passed.returncode == 0, passed.stdout + passed.stderr
    assert "slowest 1 tests" in passed.stdout
    rows = [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 1
    assert rows[0]["outcome"] == "passed"
    assert rows[0]["test"].endswith("test_sample.py::test_ok")

    over = _run_pytest_with_plugin(
        tmp_path,
        env_overrides={"TAU_TEST_LOG": str(log_file), "TAU_TEST_BUDGET": "0.000000001"},
    )
    assert over.returncode == 1, over.stdout + over.stderr
    assert "over the" in over.stdout
    assert len(log_file.read_text(encoding="utf-8").splitlines()) == 2


def test_build_jsonl_records_tracks_skipped_outcome() -> None:
    records = build_jsonl_records(
        {"t::pass": 0.1, "t::fail": 0.2, "t::skip": 0.01},
        {"t::fail"},
        skipped={"t::skip"},
        run_id="run456",
        recorded_at="2026-01-01T00:00:00+00:00",
    )
    assert [(r.test, r.outcome) for r in records] == [
        ("t::fail", "failed"),
        ("t::pass", "passed"),
        ("t::skip", "skipped"),
    ]


def test_plugin_records_skipped_outcome_in_jsonl(tmp_path: Path) -> None:
    test_file = tmp_path / "test_sample.py"
    test_file.write_text(
        "import pytest\n\n"
        "@pytest.mark.skip(reason='not needed')\n"
        "def test_skipped() -> None:\n"
        "    assert False\n",
        encoding="utf-8",
    )
    log_file = tmp_path / "logs" / "skipped.jsonl"
    done = _run_pytest_with_plugin(tmp_path, env_overrides={"TAU_TEST_LOG": str(log_file)})
    assert done.returncode == 0, done.stdout + done.stderr
    rows = [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 1
    assert rows[0]["outcome"] == "skipped"


class _FakePluginManager:
    def __init__(self) -> None:
        self.plugins: dict[str, object] = {}

    def register(self, plugin: object, name: str | None = None) -> str:
        key = name or type(plugin).__name__
        self.plugins[key] = plugin
        return key


class _FakeTerminalReporter:
    def __init__(self) -> None:
        self.lines: list[str] = []

    def write_sep(self, sep: str, title: str) -> None:
        self.lines.append(f"{sep}:{title}")

    def write_line(self, line: str, *, red: bool = False) -> None:
        self.lines.append(f"{'ERR:' if red else ''}{line}")


class _FakeConfig:
    def __init__(
        self,
        *,
        ini: dict[str, str],
        worker: bool,
    ) -> None:
        from types import SimpleNamespace

        self._ini = ini
        self.option = SimpleNamespace(basetemp=None)
        self.cleanups: list[object] = []
        self.inivalue_lines: list[tuple[str, str]] = []
        self.pluginmanager = _FakePluginManager()
        if worker:
            self.workerinput: dict[str, str] = {"workerid": "gw0"}

    def getini(self, name: str) -> str:
        return self._ini.get(name, "")

    def add_cleanup(self, func: object) -> None:
        self.cleanups.append(func)

    def addinivalue_line(self, name: str, line: str) -> None:
        self.inivalue_lines.append((name, line))


def test_plugin_xdist_worker_skips_basetemp_recording_logging_and_summary(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from collections.abc import Callable
    from types import SimpleNamespace
    from typing import Protocol, cast

    from tau.testing import plugin as tau_plugin

    class _TrackerHooks(Protocol):
        def pytest_runtest_logreport(self, report: pytest.TestReport) -> None: ...
        def pytest_sessionfinish(self, session: pytest.Session) -> None: ...
        def pytest_terminal_summary(self, terminalreporter: pytest.TerminalReporter) -> None: ...

    for key in (
        "TAU_TEST_BUDGET",
        "TAU_TEST_LOG",
        "TAU_TEST_SLOWEST",
        "TAU_ISOLATED_BASETEMP",
        "TAU_NO_SLEEP",
    ):
        monkeypatch.delenv(key, raising=False)

    worker_log = tmp_path / "worker.jsonl"
    worker_cfg = _FakeConfig(
        ini={
            "tau_test_budget": "0.001",
            "tau_test_log": str(worker_log),
            "tau_test_slowest": "5",
            "tau_isolated_basetemp": "true",
        },
        worker=True,
    )
    tau_plugin.pytest_configure(cast(pytest.Config, worker_cfg))
    assert worker_cfg.option.basetemp is None
    assert worker_cfg.cleanups == []

    worker_tracker = cast(_TrackerHooks, worker_cfg.pluginmanager.plugins["tau_duration_tracker"])
    report = cast(
        pytest.TestReport,
        SimpleNamespace(
            nodeid="tests/test_x.py::test_slow",
            duration=5.0,
            failed=False,
            skipped=False,
        ),
    )
    worker_tracker.pytest_runtest_logreport(report)

    worker_session = cast(pytest.Session, SimpleNamespace(exitstatus=pytest.ExitCode.OK))
    worker_tracker.pytest_sessionfinish(worker_session)
    assert not worker_log.exists()
    assert worker_session.exitstatus == pytest.ExitCode.OK

    worker_reporter = _FakeTerminalReporter()
    worker_tracker.pytest_terminal_summary(cast(pytest.TerminalReporter, worker_reporter))
    assert worker_reporter.lines == []

    ctrl_log = tmp_path / "controller.jsonl"
    ctrl_cfg = _FakeConfig(
        ini={
            "tau_test_budget": "0.001",
            "tau_test_log": str(ctrl_log),
            "tau_test_slowest": "5",
            "tau_isolated_basetemp": "true",
        },
        worker=False,
    )
    tau_plugin.pytest_configure(cast(pytest.Config, ctrl_cfg))
    assert ctrl_cfg.option.basetemp is not None
    assert len(ctrl_cfg.cleanups) == 1
    cast(Callable[[], None], ctrl_cfg.cleanups[0])()

    ctrl_tracker = cast(_TrackerHooks, ctrl_cfg.pluginmanager.plugins["tau_duration_tracker"])
    ctrl_tracker.pytest_runtest_logreport(report)
    ctrl_session = cast(pytest.Session, SimpleNamespace(exitstatus=pytest.ExitCode.OK))
    ctrl_tracker.pytest_sessionfinish(ctrl_session)
    assert ctrl_log.is_file()
    assert ctrl_session.exitstatus == pytest.ExitCode.TESTS_FAILED

    ctrl_reporter = _FakeTerminalReporter()
    ctrl_tracker.pytest_terminal_summary(cast(pytest.TerminalReporter, ctrl_reporter))
    assert any("slowest 1 tests" in line for line in ctrl_reporter.lines)


def test_parse_flag_variants_and_invalid() -> None:
    from tau.domain.test_durations import parse_flag

    assert parse_flag(None, default=False) is False
    assert parse_flag("", default=True) is True
    for raw in ("1", "true", "TRUE", "yes", "on"):
        assert parse_flag(raw) is True
    for raw in ("0", "false", "FALSE", "no", "off"):
        assert parse_flag(raw, default=True) is False
    with pytest.raises(ValueError, match="boolean flag"):
        parse_flag("maybe")


def test_plugin_no_sleep_opt_in_blocks_unit_sleeps_and_respects_exemptions(
    tmp_path: Path,
) -> None:
    import time as stdlib_time

    test_file = tmp_path / "test_sample.py"
    test_file.write_text(
        "import asyncio\n"
        "import time\n"
        "import pytest\n\n"
        "def _transitive_sleep() -> None:\n"
        "    time.sleep(5.0)\n\n"
        "def test_unit_short_sleep() -> None:\n"
        "    time.sleep(0.001)\n"
        "    asyncio.run(asyncio.sleep(0.001))\n\n"
        "def test_unit_zero_yield() -> None:\n"
        "    time.sleep(0)\n"
        "    asyncio.run(asyncio.sleep(0))\n\n"
        "def test_unit_sync_sleep() -> None:\n"
        "    _transitive_sleep()\n\n"
        "def test_unit_async_sleep() -> None:\n"
        "    asyncio.run(asyncio.sleep(5.0))\n\n"
        "def test_unit_bool_false_rejected() -> None:\n"
        "    time.sleep(False)\n\n"
        "@pytest.fixture\n"
        "def fake_sleep(monkeypatch: pytest.MonkeyPatch) -> list[float]:\n"
        "    seen: list[float] = []\n"
        "    monkeypatch.setattr(time, 'sleep', seen.append)\n"
        "    return seen\n\n"
        "def test_fixture_monkeypatch_not_clobbered(fake_sleep: list[float]) -> None:\n"
        "    time.sleep(2.5)\n"
        "    assert fake_sleep == [2.5]\n\n"
        "def test_in_body_monkeypatch_does_not_poison_next_test(\n"
        "    monkeypatch: pytest.MonkeyPatch,\n"
        ") -> None:\n"
        "    seen: list[float] = []\n"
        "    monkeypatch.setattr(time, 'sleep', seen.append)\n"
        "    time.sleep(1.5)\n"
        "    assert seen == [1.5]\n\n"
        "@pytest.mark.allow_sleep\n"
        "def test_allow_sleep_after_monkeypatch() -> None:\n"
        "    time.sleep(0.001)\n\n"
        "@pytest.mark.integration\n"
        "def test_integration_exempt() -> None:\n"
        "    time.sleep(0.001)\n\n"
        "@pytest.mark.conformance\n"
        "def test_conformance_exempt() -> None:\n"
        "    asyncio.run(asyncio.sleep(0.001))\n",
        encoding="utf-8",
    )

    default_run = _run_pytest_with_plugin(
        tmp_path,
        extra_args=[
            "--strict-markers",
            "-o",
            "markers=integration\nconformance",
            "-k",
            "test_unit_short_sleep or test_allow_sleep_after",
        ],
    )
    assert default_run.returncode == 0, default_run.stdout + default_run.stderr
    assert "2 passed" in default_run.stdout

    t0 = stdlib_time.perf_counter()
    guarded = _run_pytest_with_plugin(
        tmp_path,
        env_overrides={"TAU_NO_SLEEP": "1"},
        extra_args=[
            "--strict-markers",
            "-o",
            "markers=integration\nconformance",
        ],
    )
    elapsed = stdlib_time.perf_counter() - t0
    assert guarded.returncode == 1, guarded.stdout + guarded.stderr
    assert elapsed < 4.0, f"expected immediate failure without 5s sleep, took {elapsed:.2f}s"
    assert "Wall-clock sleep is forbidden" in guarded.stdout
    assert "4 failed, 6 passed" in guarded.stdout

    cli_guarded = _run_pytest_with_plugin(
        tmp_path,
        extra_args=["--tau-no-sleep", "-k", "test_unit_sync_sleep"],
    )
    assert cli_guarded.returncode == 1, cli_guarded.stdout + cli_guarded.stderr
    assert "Wall-clock sleep is forbidden" in cli_guarded.stdout

    ini_guarded = _run_pytest_with_plugin(
        tmp_path,
        extra_args=["-o", "tau_no_sleep=true", "-k", "test_unit_sync_sleep"],
    )
    assert ini_guarded.returncode == 1, ini_guarded.stdout + ini_guarded.stderr

    env_overrides_ini = _run_pytest_with_plugin(
        tmp_path,
        env_overrides={"TAU_NO_SLEEP": "0"},
        extra_args=["-o", "tau_no_sleep=true", "-k", "test_unit_short_sleep"],
    )
    assert env_overrides_ini.returncode == 0, env_overrides_ini.stdout + env_overrides_ini.stderr

    invalid_env_not_masked = _run_pytest_with_plugin(
        tmp_path,
        env_overrides={"TAU_NO_SLEEP": "maybe"},
        extra_args=["--tau-no-sleep", "-k", "test_unit_zero_yield"],
    )
    assert invalid_env_not_masked.returncode != 0
    assert "boolean flag" in (invalid_env_not_masked.stdout + invalid_env_not_masked.stderr)


def test_plugin_registers_sleep_guard_on_xdist_workers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from collections.abc import Callable
    from typing import cast

    from tau.testing import plugin as tau_plugin

    monkeypatch.setenv("TAU_NO_SLEEP", "1")
    worker_cfg = _FakeConfig(
        ini={
            "tau_test_budget": "",
            "tau_test_log": "",
            "tau_test_slowest": "10",
            "tau_isolated_basetemp": "true",
            "tau_no_sleep": "false",
        },
        worker=True,
    )
    tau_plugin.pytest_configure(cast(pytest.Config, worker_cfg))
    try:
        assert "tau_sleep_guard" in worker_cfg.pluginmanager.plugins
        assert any(
            name == "markers" and line.startswith("allow_sleep:")
            for name, line in worker_cfg.inivalue_lines
        )
    finally:
        for cleanup in worker_cfg.cleanups:
            cast(Callable[[], None], cleanup)()
