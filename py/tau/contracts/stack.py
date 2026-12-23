"""Contracts and port for stacked PR operations (`tau stack`, Model 0022)."""

from __future__ import annotations

from collections.abc import Mapping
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


@dataclass(frozen=True, slots=True)
class GraphiteBranchInfo:
    """Pure data describing a Graphite-tracked branch (e.g. from `.git/.graphite_cache_persist`)."""

    branch: str
    parent: str | None = None
    last_submitted_head: str = ""


@dataclass(frozen=True, slots=True)
class StackViolation:
    """One structured post-restack stack-linkage violation (#722)."""

    code: str
    message: str
    pr_number: int | None = None
    branch: str = ""


@dataclass(frozen=True, slots=True)
class StackVerifyOptions:
    """Optional extra checks for `verify_stack_linkage` (#722)."""

    expected_parents: Mapping[str, str] | None = None
    local_heads: Mapping[str, str] | None = None
    remote_heads: Mapping[str, str] | None = None


@dataclass(frozen=True, slots=True)
class StackVerifyReport:
    """Structured result of post-restack stack-linkage verification (#722)."""

    ok: bool
    violations: tuple[StackViolation, ...] = ()
    checked_prs: int = 0
    default_base: str = "main"
    graphite_checked: bool = False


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

    def stack_memberships(self) -> dict[int, str]: ...

    def graphite_branches(self) -> dict[str, GraphiteBranchInfo] | None: ...
