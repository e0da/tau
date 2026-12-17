"""The bus server port (TEP-0004): the config file of a bus server a host runs (ADR-0006)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import PurePath
from typing import Literal, Protocol

ServerRole = Literal["hub", "leaf"]


@dataclass(frozen=True, slots=True)
class ServerSettings:
    """The bus settings a host's servers are planned from (`bus.*` config)."""

    domain: str
    hub_domain: str
    url: str
    hub_url: str
    hub_leaf_listen: str
    store_dir: PurePath


@dataclass(frozen=True, slots=True)
class ServerPlan:
    """One bus server a host runs: a leaf for its own clients, or the hub every leaf links to."""

    role: ServerRole
    name: str
    listen: str
    store_dir: PurePath
    leaf_listen: str | None
    hub_url: str | None


class BusServer(Protocol):
    """A bus transport's server: the config file it runs a planned server from."""

    def config(self, plan: ServerPlan) -> str: ...
