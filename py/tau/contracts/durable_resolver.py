"""Typed ports for durable resolver journaling and swappable compute strategies (#675)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol

StrategyKind = Literal["pure_decider", "columnar_batch", "wasm_ecs", "external_worker"]

VALID_STRATEGY_KINDS: frozenset[StrategyKind] = frozenset(
    {
        "pure_decider",
        "columnar_batch",
        "wasm_ecs",
        "external_worker",
    }
)


class ResolverJournalError(RuntimeError):
    """Raised when reading, validating, or appending a durable resolver journal fails."""

    def __init__(self, reason: str, *, line_number: int | None = None) -> None:
        self.reason = reason
        self.line_number = line_number
        prefix = f"line {line_number}: " if line_number is not None else ""
        super().__init__(f"resolver journal error ({prefix}{reason})")


@dataclass(frozen=True, slots=True)
class JournalIntegrityReport:
    """Result of scanning a durable resolver journal for truncated or corrupted lines."""

    healthy: bool
    total_lines: int
    valid_records: int
    first_corrupt_line: int | None = None
    reason: str | None = None


class DurableSignalLike(Protocol):
    """Structural contract for a durable resolver signal envelope."""

    @property
    def signal_id(self) -> str: ...

    @property
    def node_id(self) -> str: ...

    @property
    def kind(self) -> str: ...

    @property
    def epoch(self) -> int: ...

    @property
    def payload(self) -> str: ...


class ResolverJournal[SignalT: DurableSignalLike](Protocol):
    """Outbound port for durable append-only signal persistence and integrity checking."""

    def append(self, signal: SignalT) -> None: ...

    def load(self) -> tuple[SignalT, ...]: ...

    def truncate_check(self) -> JournalIntegrityReport: ...


class ComputeStrategy[InputT, OutputT](Protocol):
    """Typed port for a swappable internal compute strategy behind a domain seam."""

    @property
    def name(self) -> str: ...

    @property
    def kind(self) -> StrategyKind: ...

    def execute(self, request: InputT) -> OutputT: ...
