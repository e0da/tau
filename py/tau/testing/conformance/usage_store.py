from datetime import UTC, datetime, timedelta
from pathlib import Path

from tau.contracts.usage import Harness, Reading
from tau.contracts.usage_store import UsageStore


class UsageStoreConformance:
    def open(self, root: Path) -> UsageStore:
        raise NotImplementedError

    def test_append_preserves_earlier_readings(self, tmp_path: Path) -> None:
        store = self.open(tmp_path)
        assert store.read() == ()
        observed = datetime(2026, 1, 1, tzinfo=UTC)
        reset = observed + timedelta(hours=3)
        first = Reading(Harness.CLAUDE, "five_hour", observed, reset, 50)
        second = Reading(Harness.CLAUDE, "five_hour", observed + timedelta(hours=1), reset, 60)
        store.append((first,))
        store.append((second,))
        assert store.read() == (first, second)
