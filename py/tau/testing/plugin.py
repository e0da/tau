"""Reusable pytest plugin: per-process isolated basetemp and opt-in duration budgets.

Load with `-p tau.testing.plugin` in `pyproject.toml` or on the pytest command line.
"""

from __future__ import annotations

import shutil
import tempfile
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import pytest

from tau.adapters.config import subprocess_env
from tau.domain.test_durations import (
    DEFAULT_SHOWN,
    build_jsonl_records,
    evaluate_durations,
    format_jsonl_lines,
    format_terminal_lines,
    parse_budget,
    parse_positive_int,
)

_FALSY = frozenset({"0", "false", "no", "off"})


@dataclass(frozen=True, slots=True)
class _PluginSettings:
    budget_seconds: float | None
    log_path: Path | None
    shown: int
    isolated_basetemp: bool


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
    raw_iso = _setting(config, env, "TAU_ISOLATED_BASETEMP", "tau_isolated_basetemp").strip()
    return _PluginSettings(
        budget_seconds=budget,
        log_path=Path(raw_log) if raw_log else None,
        shown=shown,
        isolated_basetemp=raw_iso.lower() not in _FALSY,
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


def pytest_addoption(parser: pytest.Parser) -> None:
    """Register ini options for duration budgets, JSONL logging, and basetemp isolation."""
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


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config: pytest.Config) -> None:
    """Isolate --basetemp per process and register session-scoped duration tracking."""
    settings = _load_settings(config)
    _configure_basetemp(config, enabled=settings.isolated_basetemp)
    config.pluginmanager.register(_DurationTracker(config, settings), name="tau_duration_tracker")
