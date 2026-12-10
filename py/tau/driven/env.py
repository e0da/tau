"""Sole import-fenced adapter allowed to read raw process environment variables."""

from __future__ import annotations

import os
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar

_ENV_OVERRIDES: ContextVar[dict[str, str | None] | None] = ContextVar(
    "tau_env_overrides", default=None
)


def get_env(key: str) -> str | None:
    overrides = _ENV_OVERRIDES.get()
    if overrides is not None and key in overrides:
        return overrides[key]
    return os.environ.get(key)


def snapshot() -> dict[str, str]:
    """Return process environment merged with active scoped overrides."""
    merged = dict(os.environ)
    overrides = _ENV_OVERRIDES.get()
    if overrides is not None:
        for key, value in overrides.items():
            if value is None:
                merged.pop(key, None)
            else:
                merged[key] = value
    return merged


@contextmanager
def scope(values: Mapping[str, str | None]) -> Generator[None]:
    base = _ENV_OVERRIDES.get() or {}
    token = _ENV_OVERRIDES.set({**base, **values})
    try:
        yield
    finally:
        _ENV_OVERRIDES.reset(token)
