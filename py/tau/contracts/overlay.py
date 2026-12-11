"""Types for overlay contributions (TEP-0002)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field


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
