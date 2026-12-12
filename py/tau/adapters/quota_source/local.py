import json
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

from tau.contracts.usage import Harness, Reading

_CODEX_LOOKBACK = timedelta(days=7)
_FULL_QUOTA = 100


def _object(value: object) -> dict[str, object]:
    return cast(dict[str, object], value) if isinstance(value, dict) else {}


def _decode(line: str) -> dict[str, object]:
    try:
        return _object(json.loads(line))
    except ValueError:
        return {}


def _file(path: Path) -> dict[str, object]:
    try:
        return _decode(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError):
        return {}


def _time(value: object) -> datetime | None:
    try:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return datetime.fromtimestamp(value, UTC)
        if isinstance(value, str):
            parsed = datetime.fromisoformat(value)
            if parsed.tzinfo is not None:
                return parsed.astimezone(UTC)
    except (ValueError, OverflowError, OSError):
        return None
    return None


def _reading(
    harness: Harness, name: str, observed: datetime | None, reset: object, used: object
) -> Iterator[Reading]:
    resets = _time(reset)
    if (
        observed is not None
        and resets is not None
        and observed < resets
        and isinstance(used, (int, float))
        and not isinstance(used, bool)
        and 0 <= used <= _FULL_QUOTA
    ):
        yield Reading(harness, name, observed, resets, float(used))


def _claude(path: Path) -> Iterator[Reading]:
    data = _file(path)
    observed = _time(data.get("updated_at"))
    for name, value in data.items():
        window = _object(value)
        yield from _reading(
            Harness.CLAUDE, name, observed, window.get("resets_at"), window.get("used_percentage")
        )


def _gemini(path: Path) -> Iterator[Reading]:
    data = _file(path)
    observed = _time(data.get("updated_at"))
    for name, value in _object(data.get("windows")).items():
        window = _object(value)
        yield from _reading(
            Harness.GEMINI, name, observed, window.get("resets_at"), window.get("used_percent")
        )


def _codex_snapshot(line: str, as_of: datetime) -> tuple[Reading, ...]:
    if '"token_count"' not in line:
        return ()
    event = _decode(line)
    payload = _object(event.get("payload"))
    limits = _object(payload.get("rate_limits"))
    observed = _time(event.get("timestamp"))
    if (
        event.get("type") == "event_msg"
        and payload.get("type") == "token_count"
        and limits.get("limit_id") == "codex"
        and observed is not None
        and observed <= as_of
    ):
        return tuple(_codex_windows(limits, observed))
    return ()


def _codex_events(path: Path, as_of: datetime) -> Iterator[tuple[Reading, ...]]:
    try:
        with path.open(encoding="utf-8", errors="replace") as rollout:
            yield from (_codex_snapshot(line, as_of) for line in rollout)
    except OSError:
        return


def _codex_windows(limits: dict[str, object], observed: datetime) -> Iterator[Reading]:
    for name in ("primary", "secondary"):
        window = _object(limits.get(name))
        yield from _reading(
            Harness.CODEX, name, observed, window.get("resets_at"), window.get("used_percent")
        )


def _recent_rollouts(home: Path, as_of: datetime) -> list[tuple[float, Path]]:
    cutoff = (as_of - _CODEX_LOOKBACK).timestamp()
    rollouts: list[tuple[float, Path]] = []
    for directory in ("sessions", "archived_sessions"):
        for path in (home / directory).rglob("rollout-*.jsonl"):
            try:
                modified = path.stat().st_mtime
            except OSError:
                continue
            if modified >= cutoff:
                rollouts.append((modified, path))
    return sorted(rollouts, reverse=True)


def _codex(home: Path, as_of: datetime) -> tuple[Reading, ...]:
    latest: tuple[Reading, ...] = ()
    for modified, path in _recent_rollouts(home, as_of):
        if latest and modified < latest[0].observed_at.timestamp():
            break
        for snapshot in _codex_events(path, as_of):
            if snapshot and (not latest or snapshot[0].observed_at >= latest[0].observed_at):
                latest = snapshot
    return latest


@dataclass(frozen=True, slots=True)
class LocalQuotaSource:
    home: Path
    codex_home: Path

    def read(self, as_of: datetime) -> tuple[Reading, ...]:
        return (
            *_claude(self.home / ".claude/state/rate-limits.json"),
            *_codex(self.codex_home, as_of),
            *_gemini(self.home / ".gemini/quota.json"),
        )
