"""The CI ports and types: GitHub check runs."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol


@dataclass(frozen=True, slots=True)
class CheckRun:
    name: str
    status: str
    conclusion: str
    completed_at: datetime | None


class CheckRuns(Protocol):
    def create(self, repo: str, *, token: str, fields: dict[str, str]) -> int: ...
    def runs(
        self, repo: str, *, ref: str, name: str, token: str, since: datetime
    ) -> list[CheckRun]: ...
