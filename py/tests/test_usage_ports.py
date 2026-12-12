import json
from pathlib import Path

from tau.adapters.quota_source.local import LocalQuotaSource
from tau.adapters.usage_store.jsonl import JsonlUsageStore
from tau.contracts.quota_source import QuotaSource
from tau.contracts.usage import Reading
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
