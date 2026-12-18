"""Contracts for publishing Live Dashboard tracked-state records (e0da/tau#543)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol


class DashboardPublishError(Exception):
    """Raised when a dashboard state record cannot be parsed, validated, or written."""


@dataclass(frozen=True)
class PublishResult:
    """Summary of records written or removed by `tau dashboard publish`."""

    written: int
    deleted: int


class DashboardRecordValidator(Protocol):
    """Validates a single dashboard state record against `schemas/dashboard-state.cue`."""

    def validate(self, record: Mapping[str, object]) -> None: ...


class DashboardStateWriter(Protocol):
    """Reads, persists, or removes dashboard state records keyed by `<kind>/<id>`."""

    def read(self, key: str) -> dict[str, object] | None: ...
    def list_keys(self, kind: str) -> list[str]: ...
    def write(self, key: str, record: Mapping[str, object]) -> None: ...
    def delete(self, key: str) -> None: ...
