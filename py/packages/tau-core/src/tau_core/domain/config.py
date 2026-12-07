"""Synchronous, typed hierarchical Config store with explicit precedence and Context scoping."""

from __future__ import annotations

from collections.abc import Generator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from typing import cast

ConfigMap = Mapping[str, object]

_CTX_OVERRIDES: ContextVar[tuple[ConfigMap, ...]] = ContextVar("tau_config_ctx", default=())


def _as_mapping(obj: object) -> ConfigMap | None:
    if isinstance(obj, Mapping):
        return cast(ConfigMap, obj)
    return None


def _lookup_path(mapping: ConfigMap, parts: list[str]) -> tuple[bool, object]:
    current: object = mapping
    for part in parts:
        node = _as_mapping(current)
        if node is None or part not in node:
            return False, None
        current = node[part]
    return True, current


class ConfigStore:
    """Queries hierarchical config synchronously by dotted path.

    Precedence (highest to lowest):
      1. Active Context overrides (innermost wins)
      2. Consumer-injected layers (e.g., CLI flags, env, file, defaults — ordered highest first)
    """

    def __init__(self, *layers: ConfigMap) -> None:
        self._layers: tuple[ConfigMap, ...] = layers

    def get(self, path: str) -> object:
        parts = path.split(".")
        for layer in (*reversed(_CTX_OVERRIDES.get()), *self._layers):
            found, value = _lookup_path(layer, parts)
            if found:
                return value
        raise KeyError(f"Config key not found: {path}")

    @contextmanager
    def scope(self, overrides: ConfigMap) -> Generator[None]:
        token = _CTX_OVERRIDES.set((*_CTX_OVERRIDES.get(), overrides))
        try:
            yield
        finally:
            _CTX_OVERRIDES.reset(token)
