"""Conformance tests for `StackTool` implementations."""

from __future__ import annotations

from collections.abc import Callable

from tau.contracts.stack import StackTool


def check_stack_conformance(factory: Callable[[], StackTool]) -> None:
    """Verify basic `StackTool` contract invariants."""
    tool = factory()
    assert isinstance(tool.current_branch(), str)
    assert isinstance(tool.stack_branches(), tuple)
    assert isinstance(tool.open_prs(), tuple)
    assert isinstance(tool.downstack_merging("feat/a"), bool)
