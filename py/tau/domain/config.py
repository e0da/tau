"""Synchronous, typed hierarchical Config store with derived resolvers, subscriptions & scoping."""

from __future__ import annotations

from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from typing import cast

from tau.contracts.config import ConfigMap

ConfigLayer = ConfigMap | Callable[[], ConfigMap]
ConfigSubscriber = Callable[[], None]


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
      1. Active Context overrides (innermost wins; ContextVar-isolated per asyncio.Task)
      2. Ordered layers (overrides > env > file > defaults), supporting dynamic callables
         and lazy derived resolvers (`Callable[[ConfigStore], object]`).
    """

    def __init__(self, *layers: ConfigLayer) -> None:
        self._layers: tuple[ConfigLayer, ...] = layers
        self._subscribers: list[ConfigSubscriber] = []
        self._ctx_overrides: ContextVar[tuple[ConfigMap, ...]] = ContextVar(
            f"tau_config_ctx_{id(self)}", default=()
        )
        self._resolving: ContextVar[frozenset[str]] = ContextVar(
            f"tau_config_resolving_{id(self)}", default=frozenset()
        )

    def _resolve_value(self, path: str, value: object) -> object:
        if not callable(value):
            return value
        active = self._resolving.get()
        if path in active:
            raise ValueError(f"Cycle detected while resolving derived config key: {path}")
        token = self._resolving.set(active | {path})
        try:
            resolver = cast(Callable[[ConfigStore], object], value)
            return resolver(self)
        finally:
            self._resolving.reset(token)

    def get(self, path: str) -> object:
        parts = path.split(".")
        for ctx_layer in reversed(self._ctx_overrides.get()):
            found, value = _lookup_path(ctx_layer, parts)
            if found:
                return self._resolve_value(path, value)
        for layer in self._layers:
            resolved_layer = layer() if callable(layer) else layer
            found, value = _lookup_path(resolved_layer, parts)
            if found:
                return self._resolve_value(path, value)
        raise KeyError(f"Config key not found: {path}")

    def replace_layers(self, *layers: ConfigLayer) -> None:
        """Atomically swap backing layers (Push-Async friendly) and notify subscribers."""
        self._layers = layers
        for subscriber in list(self._subscribers):
            subscriber()

    def subscribe(self, callback: ConfigSubscriber) -> Callable[[], None]:
        self._subscribers.append(callback)
        return lambda: self._subscribers.remove(callback)

    @contextmanager
    def scope(self, overrides: ConfigMap) -> Generator[None]:
        token = self._ctx_overrides.set((*self._ctx_overrides.get(), overrides))
        try:
            yield
        finally:
            self._ctx_overrides.reset(token)
