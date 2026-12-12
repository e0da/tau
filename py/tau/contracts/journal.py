"""Contracts for the tau durable journal HTTP client (#403)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, Protocol


class JournalError(RuntimeError):
    """Raised when a journal HTTP operation fails or is rejected."""

    def __init__(self, status: int, code: str, message: str = "") -> None:
        self.status = status
        self.code = code
        detail = f": {message}" if message else ""
        super().__init__(f"journal error ({status} {code}){detail}")


@dataclass(frozen=True, slots=True)
class CaptureResult:
    status: Literal["captured", "duplicate"]
    journal_seq: int | None = None


class JournalClient(Protocol):
    """Outbound port for talking to the tau journal service."""

    def health(self) -> bool: ...

    def capture(self, record: dict[str, Any]) -> CaptureResult: ...

    def query(self) -> tuple[dict[str, Any], ...]: ...

    def checkpoint(self, visibility: str) -> int: ...
