import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

from tau.adapters.quota_source.local import LocalQuotaSource
from tau.adapters.usage_store.jsonl import JsonlUsageStore
from tau.contracts.quota_source import QuotaSource
from tau.contracts.usage import Harness, Reading
from tau.contracts.usage_store import UsageStore
from tau.testing.conformance.quota_source import QuotaSourceConformance
from tau.testing.conformance.usage_store import UsageStoreConformance
from tau.testing.fakes.quota_source import FakeQuotaSource
from tau.testing.fakes.usage_store import FakeUsageStore


class TestLocal(QuotaSourceConformance):
    def open(self, root: Path, readings: tuple[Reading, ...]) -> QuotaSource:
        for reading in readings:
            cache = root / ".claude/state/rate-limits.json"
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(
                json.dumps(
                    {
                        "updated_at": reading.observed_at.timestamp(),
                        reading.window: {
                            "resets_at": reading.resets_at.timestamp(),
                            "used_percentage": reading.used_percent,
                        },
                    }
                ),
                encoding="utf-8",
            )
        return LocalQuotaSource(root, root / ".codex")


class TestFakeQuotaSource(QuotaSourceConformance):
    def open(self, root: Path, readings: tuple[Reading, ...]) -> QuotaSource:
        return FakeQuotaSource(readings)


class TestJsonl(UsageStoreConformance):
    def open(self, root: Path) -> UsageStore:
        return JsonlUsageStore(root / "history.jsonl")


class TestFakeUsageStore(UsageStoreConformance):
    def open(self, root: Path) -> UsageStore:
        return FakeUsageStore()


def test_codex_selects_latest_event_when_file_mtime_order_differs(tmp_path: Path) -> None:
    now = datetime(2026, 1, 1, 12, tzinfo=UTC)
    reset = int((now + timedelta(hours=2)).timestamp())
    codex_home = tmp_path / ".codex"
    newer_mtime = codex_home / "sessions/rollout-a.jsonl"
    older_mtime = codex_home / "archived_sessions/rollout-b.jsonl"
    for path, event_at, pct, mtime_at in (
        (newer_mtime, now - timedelta(minutes=10), 20, now - timedelta(minutes=1)),
        (older_mtime, now - timedelta(minutes=5), 30, now - timedelta(minutes=20)),
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(
                {
                    "timestamp": event_at.isoformat(),
                    "type": "event_msg",
                    "payload": {
                        "type": "token_count",
                        "rate_limits": {
                            "limit_id": "codex",
                            "primary": {"used_percent": pct, "resets_at": reset},
                        },
                    },
                }
            )
            + "\n",
            encoding="utf-8",
        )
        ts = mtime_at.timestamp()
        os.utime(path, (ts, ts))

    readings = LocalQuotaSource(tmp_path, codex_home).read(now)
    assert len(readings) == 1
    assert readings[0].harness is Harness.CODEX
    assert readings[0].used_percent == 30
