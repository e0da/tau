"""Reusable pytest plugin: per-process isolated basetemp and opt-in duration budgets.

Load with `-p tau.testing.plugin` in `pyproject.toml` or on the pytest command line.
"""

from __future__ import annotations

import asyncio
import shutil
import tempfile
import time
import uuid
from collections.abc import Awaitable, Callable, Generator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest

from tau.adapters.config import subprocess_env
from tau.domain.test_durations import (
    DEFAULT_SHOWN,
    build_jsonl_records,
    evaluate_durations,
    format_jsonl_lines,
    format_terminal_lines,
    parse_budget,
    parse_flag,
    parse_positive_int,
)

_SLEEP_EXEMPT_MARKERS = frozenset({"integration", "conformance", "allow_sleep"})
_SLEEP_ERROR = (
    "Wall-clock sleep is forbidden in unit tests (TAU_NO_SLEEP); "
    "mark @pytest.mark.integration, @pytest.mark.conformance, or @pytest.mark.allow_sleep "
    "if real I/O wait is required"
)


@dataclass(frozen=True, slots=True)
class _PluginSettings:
    budget_seconds: float | None
    log_path: Path | None
    shown: int
    isolated_basetemp: bool
    no_sleep: bool


def _is_controller(config: pytest.Config) -> bool:
    return not hasattr(config, "workerinput")


def _setting(config: pytest.Config, env: dict[str, str], env_key: str, ini_key: str) -> str:
    if env_key in env:
        return env[env_key]
    raw_ini = cast(str, config.getini(ini_key))
    return raw_ini


def _load_settings(config: pytest.Config) -> _PluginSettings:
    env = subprocess_env()
    budget = parse_budget(_setting(config, env, "TAU_TEST_BUDGET", "tau_test_budget"))
    raw_log = _setting(config, env, "TAU_TEST_LOG", "tau_test_log").strip()
    shown = parse_positive_int(
        _setting(config, env, "TAU_TEST_SLOWEST", "tau_test_slowest"),
        default=DEFAULT_SHOWN,
    )
    raw_iso = _setting(config, env, "TAU_ISOLATED_BASETEMP", "tau_isolated_basetemp")
    env_no_sleep = parse_flag(
        _setting(config, env, "TAU_NO_SLEEP", "tau_no_sleep"),
        default=False,
    )
    cli_no_sleep = bool(getattr(config.option, "tau_no_sleep", False))
    return _PluginSettings(
        budget_seconds=budget,
        log_path=Path(raw_log) if raw_log else None,
        shown=shown,
        isolated_basetemp=parse_flag(raw_iso, default=True),
        no_sleep=env_no_sleep or cli_no_sleep,
    )


def _configure_basetemp(config: pytest.Config, *, enabled: bool) -> None:
    if (
        not enabled
        or not _is_controller(config)
        or cast(str | None, config.option.basetemp) is not None
    ):
        return
    root = Path(tempfile.mkdtemp(prefix="tau-pytest-"))
    config.option.basetemp = str(root / "tmp")
    config.add_cleanup(lambda: shutil.rmtree(root, ignore_errors=True))


class _DurationTracker:
    """Session-scoped hook holder avoiding module-global mutable state."""

    def __init__(self, config: pytest.Config, settings: _PluginSettings) -> None:
        self._config = config
        self._settings = settings
        self._seconds: dict[str, float] = {}
        self._failed: set[str] = set()
        self._skipped: set[str] = set()

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        if not _is_controller(self._config):
            return
        self._seconds[report.nodeid] = self._seconds.get(report.nodeid, 0.0) + report.duration
        if report.failed:
            self._failed.add(report.nodeid)
        elif report.skipped:
            self._skipped.add(report.nodeid)

    @pytest.hookimpl(tryfirst=True)
    def pytest_sessionfinish(self, session: pytest.Session) -> None:
        if not _is_controller(self._config) or not self._seconds:
            return
        if self._settings.log_path is not None:
            self._write_log(self._settings.log_path)
        report = evaluate_durations(
            self._seconds,
            budget_seconds=self._settings.budget_seconds,
            shown=self._settings.shown,
        )
        if report.over_budget and session.exitstatus == pytest.ExitCode.OK:
            session.exitstatus = pytest.ExitCode.TESTS_FAILED

    def pytest_terminal_summary(
        self,
        terminalreporter: pytest.TerminalReporter,
    ) -> None:
        if not _is_controller(self._config) or not self._seconds:
            return
        report = evaluate_durations(
            self._seconds,
            budget_seconds=self._settings.budget_seconds,
            shown=self._settings.shown,
        )
        terminalreporter.write_sep("=", f"slowest {len(report.slowest)} tests")
        for line, is_error in format_terminal_lines(report):
            terminalreporter.write_line(line, red=is_error)

    def _write_log(self, log_path: Path) -> None:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        records = build_jsonl_records(
            self._seconds,
            self._failed,
            skipped=self._skipped,
            run_id=uuid.uuid4().hex,
            recorded_at=datetime.now(UTC).isoformat(timespec="seconds"),
        )
        lines = format_jsonl_lines(records)
        with log_path.open("a", encoding="utf-8") as handle:
            for line in lines:
                handle.write(f"{line}\n")


def _is_zero_delay(delay: object) -> bool:
    return isinstance(delay, (int, float)) and not isinstance(delay, bool) and delay == 0


class _SleepGuard:
    """Session-lifetime trampoline blocking non-zero wall-clock sleeps in non-exempt unit tests."""

    def __init__(self) -> None:
        self._orig_sleep: Callable[[float], None] = time.sleep
        self._orig_async_sleep: Callable[..., Awaitable[Any]] = asyncio.sleep
        self._active = False

    def install(self, config: pytest.Config) -> None:
        def _guarded_sleep(secs: float) -> None:
            if self._active and not _is_zero_delay(secs):
                raise RuntimeError(_SLEEP_ERROR)
            self._orig_sleep(secs)

        async def _guarded_async_sleep(delay: float, result: Any = None) -> Any:
            if self._active and not _is_zero_delay(delay):
                raise RuntimeError(_SLEEP_ERROR)
            return await self._orig_async_sleep(delay, result)

        time.sleep = _guarded_sleep
        asyncio.sleep = _guarded_async_sleep  # type: ignore[assignment]
        config.add_cleanup(self.uninstall)

    def uninstall(self) -> None:
        self._active = False
        time.sleep = self._orig_sleep
        asyncio.sleep = self._orig_async_sleep  # type: ignore[assignment]

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_call(self, item: pytest.Item) -> Generator[None]:
        if any(item.get_closest_marker(marker) is not None for marker in _SLEEP_EXEMPT_MARKERS):
            yield
            return
        self._active = True
        try:
            yield
        finally:
            self._active = False


def pytest_addoption(parser: pytest.Parser) -> None:
    """Register CLI and ini options for duration budgets, logging, basetemp, and sleep guard."""
    parser.addoption(
        "--tau-no-sleep",
        action="store_true",
        default=False,
        help="Fail non-exempt unit tests that call time.sleep or asyncio.sleep",
    )
    parser.addini(
        "tau_test_budget",
        "Opt-in per-test wall-clock budget in seconds (overridden by TAU_TEST_BUDGET)",
        default="",
    )
    parser.addini(
        "tau_test_log",
        "Opt-in JSONL path for per-test duration records (overridden by TAU_TEST_LOG)",
        default="",
    )
    parser.addini(
        "tau_test_slowest",
        "Number of slowest tests to display in summary (overridden by TAU_TEST_SLOWEST)",
        default=str(DEFAULT_SHOWN),
    )
    parser.addini(
        "tau_isolated_basetemp",
        "Give each pytest process an isolated basetemp unless --basetemp is passed",
        default="true",
    )
    parser.addini(
        "tau_no_sleep",
        "Opt-in runtime zero-sleep guard for unit tests (overridden by TAU_NO_SLEEP)",
        default="false",
    )


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config: pytest.Config) -> None:
    """Isolate --basetemp per process and register session-scoped hooks."""
    config.addinivalue_line(
        "markers",
        "allow_sleep: permit wall-clock sleep when TAU_NO_SLEEP is enabled",
    )
    settings = _load_settings(config)
    _configure_basetemp(config, enabled=settings.isolated_basetemp)
    config.pluginmanager.register(_DurationTracker(config, settings), name="tau_duration_tracker")
    if settings.no_sleep:
        guard = _SleepGuard()
        guard.install(config)
        config.pluginmanager.register(guard, name="tau_sleep_guard")
