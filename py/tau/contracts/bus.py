"""Typed contract for the bus: errors and transport ports."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from typing import Protocol


class BusError(Exception):
    """A bus action that cannot be done as asked; its message names what and why."""


class BusSession[E](Protocol):
    """One connected bus transport session."""

    async def claim_label(self, label: str, member: str) -> str | None: ...

    async def release_labels(self, member: str) -> None: ...

    async def subscribe(self, member: str, topic: str) -> None: ...

    async def unsubscribe(self, member: str, topic: str) -> None: ...

    async def subscriptions(self, member: str) -> tuple[str, ...]: ...

    async def subscribers(self, topic: str) -> tuple[str, ...]: ...

    async def publish(self, env: E, *, transport_id: str | None = None) -> None: ...

    async def fetch(
        self,
        member: str,
        *,
        timeout: float,
        on_messages: Callable[[tuple[E, ...]], None] | None = None,
    ) -> tuple[E, ...]: ...

    async def waiting(self, member: str) -> int: ...

    async def state_get(self, key: str) -> tuple[bytes | None, int]: ...

    async def state_put(self, key: str, value: bytes, revision: int) -> int | None: ...

    async def state_watermark_get(self) -> tuple[int, int]: ...

    async def state_revisions_since(self, after_seq: int) -> list[tuple[str, bytes, int]]: ...

    async def state_watermark_advance(self, new_seq: int, expected_rev: int) -> None: ...


class BusPort[E](Protocol):
    """Factory opening an async bus transport session."""

    def connect(self) -> AbstractAsyncContextManager[BusSession[E]]: ...
