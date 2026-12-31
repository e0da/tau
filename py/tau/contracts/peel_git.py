"""Contracts and port for spike-trunk peel operations (`tau git peel`)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


class PeelError(Exception):
    """A spike-trunk peel operation failed."""


class InvalidPeelInputError(PeelError):
    """Invalid branch, path, or message supplied to `tau git peel`."""


@dataclass(frozen=True, slots=True)
class PeelNewResult:
    """Result of extracting a new peel and re-basing trunk onto it."""

    branch: str
    base: str
    trunk: str
    paths: tuple[str, ...]
    peel_sha: str
    trunk_sha: str


@dataclass(frozen=True, slots=True)
class PeelFixResult:
    """Result of restoring review-fix paths from trunk onto an existing peel."""

    branch: str
    trunk: str
    paths: tuple[str, ...]
    peel_sha: str
    changed: bool


@dataclass(frozen=True, slots=True)
class PeelSyncResult:
    """Result of rebasing trunk onto base after a merged peel."""

    top_merged_peel: str
    base: str
    trunk: str
    trunk_sha: str


@dataclass(frozen=True, slots=True)
class PeelStatus:
    """Current peel chain and remaining unpeeled paths for a spike trunk."""

    trunk: str
    base: str
    peels: tuple[str, ...]
    top_peel: str | None
    remaining_paths: tuple[str, ...]


class GitPeelPort(Protocol):
    """Outbound git port for spike-trunk peel operations."""

    def current_branch(self) -> str: ...

    def default_branch(self) -> str: ...

    def is_clean(self) -> bool: ...

    def branch_exists(self, branch: str) -> bool: ...

    def rev_parse(self, ref: str) -> str: ...

    def switch_create(self, branch: str, start_point: str) -> None: ...

    def switch(self, branch: str) -> None: ...

    def restore_from(self, source: str, paths: tuple[str, ...]) -> None: ...

    def restore_changed_from(self, source: str, paths: tuple[str, ...]) -> bool:
        """Restore selected differences and report whether a change was staged."""
        ...

    def commit(self, message: str, *, allow_empty: bool = False) -> str: ...

    def reset_soft(self, target: str) -> None: ...

    def rebase_onto(self, onto: str, upstream: str, branch: str, *, rerere: bool = True) -> str: ...

    def peel_chain(self, base: str, trunk: str) -> tuple[str, ...]: ...

    def diff_names(self, start: str, end: str) -> tuple[str, ...]: ...
