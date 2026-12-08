"""The Rex pane driver: identity from $REX_BLOCK, labels via `rex block rename`."""

from __future__ import annotations

import pytest

from tau.adapters import env
from tau.adapters.pane_rex import RexPane
from tau.app import bus
from tau.contracts.pane import PaneHost

UUID = "01a253ed-aa52-7e25-bc07-1cfcc564b4a1"


def test_the_rex_pane_is_the_block_uuid_without_its_prefix() -> None:
    with env.scope({"REX_BLOCK": f"block:{UUID}"}):
        assert RexPane().identity() == UUID


@pytest.mark.parametrize("raw", ["", "block:", f"window:{UUID}", "block:../etc"])
def test_a_missing_or_foreign_rex_block_is_refused(raw: str) -> None:
    with env.scope({"REX_BLOCK": raw}), pytest.raises(ValueError, match="REX_BLOCK"):
        RexPane().identity()


class OtherHost:
    """A pane host that is not Rex: proves the bus depends only on the PaneHost port."""

    def __init__(self) -> None:
        self.label: str | None = None

    def identity(self) -> str:
        return "9f1c2d3e-0000-4000-8000-000000000001"

    def rename(self, label: str) -> None:
        self.label = label


def test_the_bus_takes_its_endpoint_from_any_pane_host() -> None:
    host: PaneHost = OtherHost()
    with env.scope({"REX_BLOCK": ""}):
        assert bus.me(host) == "9f1c2d3e-0000-4000-8000-000000000001"
