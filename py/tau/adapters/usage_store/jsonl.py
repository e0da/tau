import json
from dataclasses import dataclass
from datetime import datetime
from fcntl import LOCK_EX, LOCK_SH, flock
from pathlib import Path
from typing import TypedDict, cast

from tau.contracts.usage import Harness, Reading


class _Row(TypedDict):
    harness: str
    window: str
    observed_at: str
    resets_at: str
    used_percent: float


@dataclass(frozen=True, slots=True)
class JsonlUsageStore:
    path: Path

    def append(self, readings: tuple[Reading, ...]) -> None:
        if not readings:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as history:
            flock(history, LOCK_EX)
            for reading in readings:
                row = _Row(
                    harness=reading.harness,
                    window=reading.window,
                    observed_at=reading.observed_at.isoformat(),
                    resets_at=reading.resets_at.isoformat(),
                    used_percent=reading.used_percent,
                )
                history.write(json.dumps(row) + "\n")

    def read(self) -> tuple[Reading, ...]:
        try:
            history = self.path.open(encoding="utf-8")
        except FileNotFoundError:
            return ()
        with history:
            flock(history, LOCK_SH)
            return tuple(_reading(line) for line in history)


def _reading(line: str) -> Reading:
    row = cast(_Row, json.loads(line))
    return Reading(
        Harness(row["harness"]),
        row["window"],
        datetime.fromisoformat(row["observed_at"]),
        datetime.fromisoformat(row["resets_at"]),
        row["used_percent"],
    )
