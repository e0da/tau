# pyright: reportUntypedFunctionDecorator=false, reportUnknownMemberType=false

import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

import pytest
from pytest_bdd import given, scenarios, then, when

from tau.adapters.config import config
from tau.adapters.usage_store.journal import JournalUsageStore
from tau.entrypoints.cli import main

scenarios(str(Path(__file__).resolve().parents[2] / "docs/specs/usage.feature"))

type Report = dict[str, list[dict[str, object]] | str]


@dataclass
class Scenario:
    home: Path
    now: datetime
    report: Report = field(default_factory=dict)


@pytest.fixture
def ctx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Scenario]:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    monkeypatch.delenv("TAU_JOURNAL_URL", raising=False)
    with config.scope({"paths": {"data_dir": tmp_path / "data"}}):
        yield Scenario(tmp_path, datetime.now(UTC) - timedelta(minutes=1))


def _write(path: Path, data: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data, encoding="utf-8")


def _claude(ctx: Scenario, at: datetime, used: int) -> None:
    _write(
        ctx.home / ".claude/state/rate-limits.json",
        json.dumps(
            {
                "updated_at": at.timestamp(),
                "five_hour": {
                    "used_percentage": used,
                    "resets_at": (ctx.now + timedelta(hours=1)).timestamp(),
                },
            }
        ),
    )


def _sources(ctx: Scenario, at: datetime, used: int) -> None:
    _claude(ctx, at, used)
    reset = ctx.now + timedelta(hours=1)
    _write(
        ctx.home / ".gemini/quota.json",
        json.dumps(
            {
                "updated_at": at.isoformat(),
                "windows": {"pro": {"used_percent": used, "resets_at": reset.isoformat()}},
            }
        ),
    )
    window = {"used_percent": used, "resets_at": reset.timestamp()}
    event = {
        "type": "event_msg",
        "timestamp": at.isoformat(),
        "payload": {
            "type": "token_count",
            "rate_limits": {"limit_id": "codex", "primary": window, "secondary": window},
        },
    }
    _write(
        ctx.home / "codex/sessions/rollout-test.jsonl",
        json.dumps(event) + '\n{"truncated"',
    )


def _command(action: str, capsys: pytest.CaptureFixture[str]) -> Report:
    with pytest.raises(SystemExit) as finished:
        main(["usage", action, "--json"])
    assert finished.value.code == 0
    return cast(Report, json.loads(capsys.readouterr().out))


@given("two local quota snapshots from Claude, Codex and Gemini")
def _first_snapshot(ctx: Scenario) -> None:
    _sources(ctx, ctx.now - timedelta(minutes=30), 50)


@when("I sample each snapshot through the CLI")
def _sample_twice(ctx: Scenario, capsys: pytest.CaptureFixture[str]) -> None:
    assert len(_windows(_command("sample", capsys))) == 4
    _sources(ctx, ctx.now, 70)
    ctx.report = _command("sample", capsys)


@then("status shows the latest reading per window")
def _status(ctx: Scenario, capsys: pytest.CaptureFixture[str]) -> None:
    report = _command("status", capsys)
    assert report == ctx.report
    assert [window["used_percent"] for window in _windows(report)] == [70] * 4


def _windows(report: Report) -> list[dict[str, object]]:
    windows: list[dict[str, object]] = []
    for readings in report.values():
        assert isinstance(readings, list)
        windows.extend(readings)
    return windows


@then("project estimates burn and exhaustion from the stored readings")
def _project(capsys: pytest.CaptureFixture[str]) -> None:
    windows = _windows(_command("project", capsys))
    assert len(windows) == 4
    for window in windows:
        assert window["burn_percent_per_hour"] == 40
        assert window["projected_percent_at_reset"] == 110
        assert window["hours_to_exhaustion"] == pytest.approx(0.733, abs=0.005)
    with pytest.raises(SystemExit) as finished:
        main(["usage", "project"])
    assert finished.value.code == 0
    text = capsys.readouterr().out
    assert "burn 40.0%/h" in text
    assert "projected 110.0%" in text
    assert "exhaustion 0.7" in text


@then("the original observations are still in the history")
def _history(ctx: Scenario) -> None:
    del ctx
    readings = JournalUsageStore().read()
    assert [r.used_percent for r in readings] == [50] * 4 + [70] * 4


@given("Claude has a usable quota cache and the other harnesses have no usable data")
def _unavailable(ctx: Scenario) -> None:
    _claude(ctx, ctx.now, 25)
    _write(ctx.home / ".gemini/quota.json", "{invalid")


@when("I sample the local quotas through the CLI")
def _sample_once(ctx: Scenario, capsys: pytest.CaptureFixture[str]) -> None:
    ctx.report = _command("sample", capsys)


@then("Claude has a reading and the other harnesses are unavailable")
def _partial(ctx: Scenario, capsys: pytest.CaptureFixture[str]) -> None:
    assert isinstance(claude := ctx.report["claude"], list)
    assert claude[0]["used_percent"] == 25
    assert ctx.report["codex"] == ctx.report["gemini"] == "unavailable"
    with pytest.raises(SystemExit) as finished:
        main(["usage", "status"])
    assert finished.value.code == 0
    text = capsys.readouterr().out
    assert "claude five_hour: 25.0%" in text
    assert "codex: unavailable" in text
    assert "gemini: unavailable" in text
