"""Structured JSONL telemetry emitter with Context-scoped fields (OTel-compatible)."""

from __future__ import annotations

import json
import sys
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import TextIO

_TELEMETRY_CTX: ContextVar[dict[str, object] | None] = ContextVar("tau_telemetry_ctx", default=None)


@contextmanager
def scope(fields: Mapping[str, object]) -> Generator[None]:
    base = _TELEMETRY_CTX.get() or {}
    token = _TELEMETRY_CTX.set({**base, **fields})
    try:
        yield
    finally:
        _TELEMETRY_CTX.reset(token)


def emit(
    event: str,
    *,
    level: str = "info",
    fields: Mapping[str, object] | None = None,
    stream: TextIO | None = None,
) -> dict[str, object]:
    record: dict[str, object] = {
        "timestamp": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "level": level,
        "event": event,
        **(_TELEMETRY_CTX.get() or {}),
        **(fields or {}),
    }
    target = stream if stream is not None else sys.stdout
    target.write(json.dumps(record, sort_keys=True) + "\n")
    target.flush()
    return record
