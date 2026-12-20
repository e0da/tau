"""Contracts and port for stacked PR operations (`tau stack`, Model 0022)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from tau.contracts.pr import PRRef


class StackError(Exception):
    """Base error for stack operations."""


class SingleStackViolation(StackError):
    """Refused creating a parallel `base=main` PR while an active stack is open (#654)."""

    def __init__(
        self,
        message: str,
        *,
        active_top: str,
        open_main_prs: tuple[int, ...] = (),
    ) -> None:
        super().__init__(message)
        self.active_top = active_top
        self.open_main_prs = open_main_prs


class StackPreconditionError(StackError):
    """A stack operation precondition failed."""


@dataclass(frozen=True, slots=True)
class StackBranch:
    """One branch layer in a linear stack, bottom-to-top."""

    name: str
    base: str
    pr_number: int | None = None
    head_oid: str = ""
    ci_green: bool = False
    approved: bool = False
    draft: bool = False


@dataclass(frozen=True, slots=True)
class StackStatus:
    """Current stack topology, active top branch, and sound merge point."""

    branches: tuple[StackBranch, ...]
    active_top: str | None = None
    merge_point: int | None = None


@dataclass(frozen=True, slots=True)
class StackPlan:
    """Deterministic, side-effect-free plan for a stack operation."""

    action: str
    branch: str
    target_base: str
    commands: tuple[str, ...]
    push: bool = False
    reason: str = ""


class StackTool(Protocol):
    """Outbound port for `tau stack` operations."""

    def current_branch(self) -> str: ...

    def stack_branches(self) -> tuple[StackBranch, ...]: ...

    def open_prs(self) -> tuple[PRRef, ...]: ...

    def remote_head(self, branch: str) -> str: ...

    def last_pushed_head(self, branch: str) -> str: ...

    def downstack_merging(self, branch: str) -> bool: ...

    def rebase_onto(self, branch: str, target_base: str) -> None: ...

    def sync_local_after_merge(
        self, merged_branch: str, upstack_branches: tuple[str, ...]
    ) -> None: ...

    def link_branch(self, branch: str, parent: str) -> None: ...

    def submit_pr(
        self,
        *,
        branch: str,
        base: str,
        title: str,
        body: str = "",
        draft: bool = False,
    ) -> int: ...
