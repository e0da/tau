from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

GateStatus = Literal["running", "passed", "failed"]


@dataclass(frozen=True)
class D094Ref:
    id: str
    sha: str
    at: str


@dataclass(frozen=True)
class GateVerdict:
    tree_sha: str
    status: GateStatus
    run: D094Ref
    tree: D094Ref
    engine: D094Ref
    killed: int = 0
    survived: int = 0
    survivors: tuple[str, ...] = ()


@dataclass(frozen=True)
class LockHolder:
    pid: int
    tree_sha: str
    started_at: str
