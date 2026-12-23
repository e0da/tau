"""Port for fetching served modules from a local dev server (#728)."""

from __future__ import annotations

from typing import Protocol


class DevServerFetchError(Exception):
    """Raised when fetching a served module from a local dev server fails."""


class Devserver(Protocol):
    """Port for fetching raw bytes from a local dev server URL."""

    def fetch_bytes(self, url: str, *, timeout_s: float = 5.0) -> bytes:
        """Fetch raw response bytes from `url` or raise `DevServerFetchError`."""
        ...
