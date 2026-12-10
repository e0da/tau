"""The Rex terminal driver: identity from $REX_BLOCK, labels via `rex block rename`."""

from __future__ import annotations

import pytest

from tau.adapters import env
from tau.adapters.terminal_rex import RexTerminal
from tau.app.bus import member
from tau.contracts.terminal import Terminal

UUID = "01a253ed-aa52-7e25-bc07-1cfcc564b4a1"
MEMBER = "member_01m99yvajjfrjvr1rwzk2p9d51"  # the TypeID over UUID
OTHER = "member_01h455vb4pex5vsknk084sn02q"


def test_a_rex_pane_is_the_member_typeid_over_its_block_uuid() -> None:
    with env.scope({"REX_BLOCK": f"block:{UUID}"}):
        assert RexTerminal().identity() == MEMBER


@pytest.mark.parametrize("raw", ["", "block:", f"window:{UUID}", "block:../etc"])
def test_a_missing_or_foreign_rex_block_is_refused(raw: str) -> None:
    with env.scope({"REX_BLOCK": raw}), pytest.raises(ValueError, match="REX_BLOCK"):
        RexTerminal().identity()


class OtherTerminal:
    """A terminal that is not Rex: proves the bus depends only on the Terminal port."""

    def __init__(self) -> None:
        self.label: str | None = None

    def identity(self) -> str:
        return OTHER

    def rename(self, label: str) -> None:
        self.label = label


def test_the_bus_takes_its_member_from_any_terminal() -> None:
    host: Terminal = OtherTerminal()
    with env.scope({"REX_BLOCK": ""}):
        assert member.get(terminal=host) == OTHER
