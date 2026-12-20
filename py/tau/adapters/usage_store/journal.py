"""Journal-backed usage metrics store (#649)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, cast

from tau.adapters.journal_outbox import default_journal_client
from tau.contracts.journal import JournalClient
from tau.contracts.usage import Harness, Reading
from tau.domain.journal import build_journal_record, query_all

USAGE_KIND = "usage_metric"


class JournalUsageStore:
    """Durable journal adapter for usage readings."""

    def __init__(self, *, journal_client: JournalClient | None = None) -> None:
        self._client: JournalClient = (
            journal_client if journal_client is not None else default_journal_client()
        )

    def append(self, readings: tuple[Reading, ...]) -> None:
        for reading in readings:
            observed = reading.observed_at.isoformat()
            resets = reading.resets_at.isoformat()
            self._client.capture(
                build_journal_record(
                    kind=USAGE_KIND,
                    external_id=f"{reading.harness}:{reading.window}",
                    observed_at=observed,
                    source_updated_at=observed,
                    payload={
                        "harness": str(reading.harness),
                        "window": reading.window,
                        "observed_at": observed,
                        "resets_at": resets,
                        "used_percent": reading.used_percent,
                    },
                )
            )

    def read(self) -> tuple[Reading, ...]:
        records = query_all(self._client, kind=USAGE_KIND)
        readings: list[Reading] = []
        for entry in records:
            payload = entry.get("payload")
            if not isinstance(payload, dict):
                continue
            row = cast(dict[str, Any], payload)
            readings.append(
                Reading(
                    Harness(str(row["harness"])),
                    str(row["window"]),
                    datetime.fromisoformat(str(row["observed_at"])),
                    datetime.fromisoformat(str(row["resets_at"])),
                    float(row["used_percent"]),
                )
            )
        return tuple(readings)
