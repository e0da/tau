from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

MutantStatus = Literal["killed", "survived", "no_coverage", "cached_killed", "cached_survived"]

OPERATOR_VERSION = "v2-high-signal"


@dataclass(frozen=True)
class MutationOptions:
    cache_path: Path | None = None
    fast_only: bool = False
    fast_threshold_s: float = 0.05
    timeout_s: float = 2.0
    diff_base: str | None = None
    repo_root: Path | None = None
    telemetry_path: Path | None = None
    kill_matrix_path: Path | None = None
    survivors_out_path: Path | None = None
    operators: Literal["core", "full"] = "full"


@dataclass(frozen=True)
class MutantSpec:
    mutant_id: int
    module_name: str
    qualname: str
    filename: str
    func_lineno: int
    lineno: int
    node_index: int
    op_kind: str
    op_target: str
    description: str
    func_ast_hash: str
    operator_class: str = "unknown"


@dataclass(frozen=True)
class MutantResult:
    spec: MutantSpec
    status: MutantStatus
    killed_by: str | None = None
    killing_tests: tuple[str, ...] = ()
    passed_tests: tuple[str, ...] = ()
    covering_tests: tuple[str, ...] = ()
    duration_ms: float = 0.0
    tests_run: int = 0


@dataclass(frozen=True)
class CacheEntry:
    status: Literal["killed", "survived"]
    killed_by: str | None


@dataclass(frozen=True)
class SlowTestStat:
    nodeid: str
    duration_ms: float
    fixtures: tuple[str, ...] = ()
    suggested_scope: str = "function"


@dataclass(frozen=True)
class MutationReport:
    total: int
    killed: int
    survived: int
    no_coverage: int
    cached: int
    duration_ms: float
    survivors: tuple[MutantResult, ...]
    uncovered: tuple[MutantResult, ...] = ()
    unmutatable: tuple[str, ...] = ()
    p50_ms: float = 0.0
    p95_ms: float = 0.0
    max_ms: float = 0.0
    slow_tests: tuple[SlowTestStat, ...] = ()

    @property
    def kill_rate_pct(self) -> float:
        evaluated = self.killed + self.survived
        if evaluated == 0:
            return 100.0
        return round((self.killed / evaluated) * 100.0, 1)
