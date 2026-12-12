from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class Harness(StrEnum):
    CLAUDE = "claude"
    CODEX = "codex"
    GEMINI = "gemini"


@dataclass(frozen=True, slots=True)
class Reading:
    harness: Harness
    window: str
    observed_at: datetime
    resets_at: datetime
    used_percent: float


@dataclass(frozen=True, slots=True)
class Projection:
    reading: Reading
    burn_percent_per_hour: float | None
    projected_percent_at_reset: float | None
    hours_to_exhaustion: float | None
