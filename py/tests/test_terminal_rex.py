"""The Rex terminal driver: identity from the Rex block id, labels via `rex block rename`."""

from __future__ import annotations

from uuid import UUID

import pytest

from tau.adapters.terminal.rex import RexTerminal
from tau.app.bus import member
from tau.contracts.process import Exit, ProcessError
from tau.testing.fakes.process import Call, FakeProcess
from tau.testing.fakes.terminal import FakeTerminal

BLOCK = "01a253ed-aa52-7e25-bc07-1cfcc564b4a1"
MEMBER = "member_01m99yvajjfrjvr1rwzk2p9d51"  # the TypeID over BLOCK


def _rex(status: int = 0) -> FakeProcess:
    return FakeProcess({"rex": lambda call: Exit(call.argv, status, b"", b"no such block\n")})


def test_a_rex_pane_is_its_block_uuid() -> None:
    assert RexTerminal(f"block:{BLOCK}", _rex()).identity() == UUID(BLOCK)


@pytest.mark.parametrize("raw", ["", "block:", f"window:{BLOCK}", "block:../etc"])
def test_a_missing_or_foreign_rex_block_is_refused(raw: str) -> None:
    with pytest.raises(ValueError, match="REX_BLOCK"):
        RexTerminal(raw, _rex()).identity()


def test_rename_labels_the_block_through_rex() -> None:
    rex = _rex()
    RexTerminal(f"block:{BLOCK}", rex).rename("builder")
    assert rex.calls == [
        Call(("rex", "block", "rename", f"block:{BLOCK}", "builder"), None, None, b"")
    ]


def test_a_failed_rename_raises() -> None:
    with pytest.raises(ProcessError, match="no such block"):
        RexTerminal(f"block:{BLOCK}", _rex(status=1)).rename("builder")


def test_a_member_is_the_member_typeid_over_its_pane() -> None:
    assert member.get(terminal=FakeTerminal(UUID(BLOCK))) == MEMBER
