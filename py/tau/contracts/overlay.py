"""Types for overlay contributions (TEP-0002)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class ConfigContribution:
    """One repo's config contribution.

    `values` maps dotted keys to values. `overrides` maps each key it sets that a ring beneath
    holds (a policy) to a reason. `guarantees` maps each key it freezes for the rings inside it
    to a reason; it may freeze a key it inherited, which promotes that policy to a guarantee.
    """

    repo: str
    values: Mapping[str, object]
    overrides: Mapping[str, str] = field(default_factory=dict[str, str])
    guarantees: Mapping[str, str] = field(default_factory=dict[str, str])


class OverlayConflict(Exception):
    """A contribution the chain refuses: an undeclared override, a missing reason, or a clash."""


class OverlayPort(Protocol):
    """Where the top overlay's contribution and this host's are read, and the generated config
    is written. The host layer is the innermost: it may override, never break a guarantee."""

    @property
    def repo(self) -> str: ...
    def contribution(self) -> Mapping[str, object]: ...
    def host(self) -> Mapping[str, object]: ...
    def generated(self) -> str | None: ...
    def write_generated(self, text: str) -> None: ...
