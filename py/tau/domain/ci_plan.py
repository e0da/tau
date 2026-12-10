"""What `tau ci run` runs, by the kind of repo it runs in: one CI for tau and every overlay."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class RepoKind(Enum):
    TAU = "tau"
    OVERLAY = "overlay"


@dataclass(frozen=True)
class Stage:
    name: str
    argv: tuple[str, ...]


_PLANS: dict[RepoKind, tuple[Stage, ...]] = {
    RepoKind.TAU: (Stage("repo checks", ("mise", "run", "check")),),
    RepoKind.OVERLAY: (
        Stage("lockfile is current", ("uv", "lock", "--check")),
        Stage("config contribution merges", ("tau", "overlay", "sync", "--validate")),
    ),
}


def plan(kind: RepoKind) -> tuple[Stage, ...]:
    """The stages for `kind`, in order; the first failure ends the run."""
    return _PLANS[kind]
