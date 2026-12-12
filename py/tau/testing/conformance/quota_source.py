from datetime import UTC, datetime, timedelta
from pathlib import Path

from tau.contracts.quota_source import QuotaSource
from tau.contracts.usage import Harness, Reading


class QuotaSourceConformance:
    def open(self, root: Path, readings: tuple[Reading, ...]) -> QuotaSource:
        raise NotImplementedError

    def test_empty_source_returns_no_reading(self, tmp_path: Path) -> None:
        assert self.open(tmp_path, ()).read(datetime.now(UTC)) == ()

    def test_source_keeps_observation_time(self, tmp_path: Path) -> None:
        observed = datetime(2026, 1, 1, tzinfo=UTC)
        reading = Reading(Harness.CLAUDE, "five_hour", observed, observed + timedelta(hours=4), 40)
        source = self.open(tmp_path, (reading,))
        assert source.read(observed + timedelta(hours=1)) == (reading,)
