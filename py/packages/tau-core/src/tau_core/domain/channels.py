"""Software Channels and strictly boolean Feature Flags with Context scoping & live switching."""

from __future__ import annotations

from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar

ChannelName = str
FlagSubscriber = Callable[[ChannelName], None]

_CHANNEL_CTX: ContextVar[ChannelName | None] = ContextVar("tau_channel_ctx", default=None)
_FLAG_CTX: ContextVar[dict[str, bool] | None] = ContextVar("tau_flag_ctx", default=None)


class ChannelStore:
    """Cascading inheritable boolean feature flag store (Model 0001).

    Resolution precedence (proven in Z3 Model 0001):
      Context flag override > Active channel (Context or store) > Parent channel > stable base
    """

    def __init__(
        self,
        stable: Mapping[str, bool],
        channels: Mapping[ChannelName, tuple[ChannelName, Mapping[str, bool]]] | None = None,
        active_channel: ChannelName = "stable",
    ) -> None:
        self._stable = dict(stable)
        self._channels: dict[ChannelName, tuple[ChannelName, dict[str, bool]]] = {
            name: (parent, dict(overrides))
            for name, (parent, overrides) in (channels or {}).items()
        }
        self._validate_acyclic()
        if active_channel != "stable" and active_channel not in self._channels:
            raise ValueError(f"Unknown channel: {active_channel}")
        self._active_channel = active_channel
        self._subscribers: list[FlagSubscriber] = []

    def _validate_acyclic(self) -> None:
        for name in self._channels:
            seen: set[str] = {name}
            curr = name
            while curr != "stable":
                parent, _ = self._channels[curr]
                if parent in seen:
                    raise ValueError(f"Cycle detected in channel inheritance: {name}")
                if parent != "stable" and parent not in self._channels:
                    raise ValueError(f"Unknown parent channel '{parent}' for '{curr}'")
                seen.add(parent)
                curr = parent

    @property
    def active_channel(self) -> ChannelName:
        return _CHANNEL_CTX.get() or self._active_channel

    def switch_channel(self, channel: ChannelName) -> None:
        if channel != "stable" and channel not in self._channels:
            raise ValueError(f"Unknown channel: {channel}")
        self._active_channel = channel
        for subscriber in list(self._subscribers):
            subscriber(channel)

    def subscribe(self, callback: FlagSubscriber) -> Callable[[], None]:
        self._subscribers.append(callback)
        return lambda: self._subscribers.remove(callback)

    def enabled(self, flag: str) -> bool:
        if flag not in self._stable:
            raise KeyError(f"Unknown feature flag: {flag}")
        ctx_flags = _FLAG_CTX.get()
        if ctx_flags is not None and flag in ctx_flags:
            return ctx_flags[flag]

        curr = self.active_channel
        while curr != "stable":
            parent, overrides = self._channels[curr]
            if flag in overrides:
                return overrides[flag]
            curr = parent
        return self._stable[flag]

    @contextmanager
    def scope(
        self,
        *,
        channel: ChannelName | None = None,
        flags: Mapping[str, bool] | None = None,
    ) -> Generator[None]:
        if channel is not None and channel != "stable" and channel not in self._channels:
            raise ValueError(f"Unknown channel: {channel}")
        chan_token = _CHANNEL_CTX.set(channel) if channel is not None else None
        base_flags = _FLAG_CTX.get() or {}
        flag_token = _FLAG_CTX.set({**base_flags, **flags}) if flags is not None else None
        try:
            yield
        finally:
            if flag_token is not None:
                _FLAG_CTX.reset(flag_token)
            if chan_token is not None:
                _CHANNEL_CTX.reset(chan_token)
