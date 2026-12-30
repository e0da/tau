"""Typed configuration contract and dotted-path overloads for tau."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Literal, Protocol, overload

ConfigMap = Mapping[str, object]
RunTier = Literal["main", "pr"]

_PATH_KEYS: frozenset[str] = frozenset(
    {
        "paths.data_dir",
        "paths.config_file",
        "paths.local_config_file",
        "bus.store_dir",
        "chatgpt.out_dir",
        "chatgpt.profile_dir",
    }
)


class Config(Protocol):
    """Port satisfied by ConfigStore for typed semantic config access."""

    def get(self, path: str) -> object: ...
    def scope(self, overrides: ConfigMap) -> AbstractContextManager[None]: ...
    def subscribe(self, callback: Callable[[], None]) -> Callable[[], None]: ...


class TauConfig:
    """Typed semantic dotted-path view over a ConfigStore."""

    def __init__(self, backend: Config) -> None:
        self._backend = backend

    @overload
    def get(self, path: Literal["paths.data_dir"]) -> Path: ...
    @overload
    def get(self, path: Literal["paths.config_file"]) -> Path: ...
    @overload
    def get(self, path: Literal["paths.local_config_file"]) -> Path: ...
    @overload
    def get(self, path: Literal["chatgpt.out_dir"]) -> Path: ...
    @overload
    def get(self, path: Literal["chatgpt.profile_dir"]) -> Path: ...
    @overload
    def get(self, path: Literal["ci.run.id"]) -> str: ...
    @overload
    def get(self, path: Literal["ci.run.repo"]) -> str: ...
    @overload
    def get(self, path: Literal["ci.run.workflow"]) -> str: ...
    @overload
    def get(self, path: Literal["ci.run.job"]) -> str: ...
    @overload
    def get(self, path: Literal["ci.run.commit_sha"]) -> str: ...
    @overload
    def get(self, path: Literal["ci.run.outcome"]) -> str: ...
    @overload
    def get(self, path: Literal["ci.run.event_name"]) -> str: ...
    @overload
    def get(self, path: Literal["ci.run.tier"]) -> RunTier: ...
    @overload
    def get(self, path: Literal["bus.url"]) -> str: ...
    @overload
    def get(self, path: Literal["bus.user"]) -> str: ...
    @overload
    def get(self, path: Literal["bus.password"]) -> str: ...
    @overload
    def get(self, path: Literal["bus.domain"]) -> str: ...
    @overload
    def get(self, path: Literal["bus.hub_domain"]) -> str: ...
    @overload
    def get(self, path: Literal["bus.hub_url"]) -> str: ...
    @overload
    def get(self, path: Literal["bus.hub_leaf_listen"]) -> str: ...
    @overload
    def get(self, path: Literal["bus.store_dir"]) -> Path: ...
    @overload
    def get(self, path: Literal["bus.max_bytes"]) -> int: ...
    @overload
    def get(self, path: Literal["bus.max_msgs"]) -> int: ...
    @overload
    def get(self, path: Literal["broker.url"]) -> str: ...
    @overload
    def get(self, path: Literal["broker.bearer_token"]) -> str: ...
    @overload
    def get(self, path: Literal["broker.review_bearer_token"]) -> str: ...
    @overload
    def get(self, path: Literal["rex.block"]) -> str: ...
    @overload
    def get(self, path: Literal["pr.wip_cap"]) -> int: ...
    @overload
    def get(self, path: Literal["pr.authority_mode"]) -> str: ...
    @overload
    def get(self, path: Literal["pr.body_profile"]) -> str: ...
    @overload
    def get(self, path: Literal["pr.integrator_principal"]) -> str: ...
    @overload
    def get(self, path: Literal["pr.review_principal"]) -> str: ...
    @overload
    def get(self, path: Literal["pr.principal_map"]) -> object: ...
    @overload
    def get(self, path: Literal["deck.file"]) -> str: ...
    def get(self, path: str) -> object:
        raw = self._backend.get(path)
        result: object
        if path in _PATH_KEYS:
            result = raw.expanduser() if isinstance(raw, Path) else Path(str(raw)).expanduser()
        elif path == "pr.wip_cap":
            result = int(str(raw))
        elif path == "pr.principal_map":
            result = raw
        elif path == "ci.run.tier":
            val = str(raw)
            if val not in ("main", "pr"):
                raise ValueError(f"Invalid ci.run.tier value: {val!r}")
            result = val
        else:
            result = str(raw)
        return result

    def scope(self, overrides: ConfigMap) -> AbstractContextManager[None]:
        return self._backend.scope(overrides)

    def subscribe(self, callback: Callable[[], None]) -> Callable[[], None]:
        return self._backend.subscribe(callback)
