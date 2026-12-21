"""Pure swappable compute strategy registry and deterministic workload selector (#675).

Implements the modeled ComputeStrategy seam behind typed ports (Model 0025):
  - Strategy kinds: ``pure_decider``, ``columnar_batch``, ``wasm_ecs``, ``external_worker``
  - Immutable strategy registration with deterministic ordering
  - Deterministic workload-profile selection with fail-closed unknown strategy errors
"""

from __future__ import annotations

from dataclasses import dataclass

from tau.contracts.durable_resolver import (
    VALID_STRATEGY_KINDS,
    ComputeStrategy,
    StrategyKind,
)

__all__ = [
    "COLUMNAR_BATCH_THRESHOLD",
    "VALID_STRATEGY_KINDS",
    "ComputeStrategyError",
    "ComputeStrategyRegistry",
    "DuplicateStrategyError",
    "RegisteredStrategy",
    "StrategyKind",
    "UnknownStrategyError",
    "WorkloadProfile",
    "select_strategy_kind",
    "validate_strategy_kind",
]

COLUMNAR_BATCH_THRESHOLD = 64


class ComputeStrategyError(ValueError):
    """Raised when compute strategy registration or selection violates domain invariants."""


class UnknownStrategyError(ComputeStrategyError):
    """Raised fail-closed when a strategy name or kind is unknown or unregistered."""


class DuplicateStrategyError(ComputeStrategyError):
    """Raised when registering a compute strategy whose name is already registered."""


@dataclass(frozen=True, slots=True)
class WorkloadProfile:
    """Pure description of a workload used to deterministically select a compute strategy."""

    batch_size: int = 1
    requires_external_io: bool = False
    requires_sandbox: bool = False
    ecs_simulation: bool = False
    preferred_kind: StrategyKind | None = None
    preferred_name: str | None = None


@dataclass(frozen=True, slots=True)
class RegisteredStrategy[InputT, OutputT]:
    """Immutable registry entry pairing a compute strategy with its selection priority."""

    strategy: ComputeStrategy[InputT, OutputT]
    priority: int = 0


def validate_strategy_kind(kind: str) -> StrategyKind:
    """Validate and narrow a strategy kind string, failing closed on unknown values."""
    if kind not in VALID_STRATEGY_KINDS:
        raise UnknownStrategyError(f"Unknown compute strategy kind: {kind!r}")
    return kind


def _require_int(value: object, *, field: str, minimum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ComputeStrategyError(f"{field} must be an integer, got {value!r}")
    if minimum is not None and value < minimum:
        raise ComputeStrategyError(f"{field} must be >= {minimum}, got {value}")
    return value


def _validate_profile(profile: WorkloadProfile) -> None:
    _require_int(profile.batch_size, field="Workload batch_size", minimum=1)
    if profile.preferred_kind is not None:
        validate_strategy_kind(profile.preferred_kind)


def select_strategy_kind(profile: WorkloadProfile) -> StrategyKind:
    """Deterministically map a workload profile to a canonical compute strategy kind."""
    _validate_profile(profile)
    selected: StrategyKind
    if profile.preferred_kind is not None:
        selected = profile.preferred_kind
    elif profile.requires_external_io:
        selected = "external_worker"
    elif profile.requires_sandbox or profile.ecs_simulation:
        selected = "wasm_ecs"
    elif profile.batch_size >= COLUMNAR_BATCH_THRESHOLD:
        selected = "columnar_batch"
    else:
        selected = "pure_decider"
    return selected


@dataclass(frozen=True, slots=True)
class ComputeStrategyRegistry[InputT, OutputT]:
    """Pure immutable registry for swappable compute strategies."""

    _entries: tuple[RegisteredStrategy[InputT, OutputT], ...] = ()

    def register(
        self,
        strategy: ComputeStrategy[InputT, OutputT],
        *,
        priority: int = 0,
    ) -> ComputeStrategyRegistry[InputT, OutputT]:
        """Return a new registry with ``strategy`` registered in deterministic order."""
        cleaned = strategy.name.strip()
        if not cleaned or cleaned != strategy.name:
            raise ComputeStrategyError(f"Invalid compute strategy name: {strategy.name!r}")
        validate_strategy_kind(strategy.kind)
        validated_priority = _require_int(priority, field="Strategy priority")
        if any(entry.strategy.name == cleaned for entry in self._entries):
            raise DuplicateStrategyError(f"Compute strategy already registered: {cleaned!r}")
        updated = tuple(
            sorted(
                (
                    *self._entries,
                    RegisteredStrategy(strategy=strategy, priority=validated_priority),
                ),
                key=lambda entry: (-entry.priority, entry.strategy.name),
            )
        )
        return ComputeStrategyRegistry(_entries=updated)

    def get(self, name: str) -> ComputeStrategy[InputT, OutputT]:
        """Look up a registered strategy by exact name, failing closed if unknown."""
        for entry in self._entries:
            if entry.strategy.name == name:
                return entry.strategy
        raise UnknownStrategyError(f"Unknown compute strategy: {name!r}")

    def list_strategies(
        self,
        *,
        kind: StrategyKind | None = None,
    ) -> tuple[ComputeStrategy[InputT, OutputT], ...]:
        """Return registered strategies in deterministic ``(-priority, name)`` order."""
        if kind is not None:
            validated_kind = validate_strategy_kind(kind)
            return tuple(
                entry.strategy for entry in self._entries if entry.strategy.kind == validated_kind
            )
        return tuple(entry.strategy for entry in self._entries)

    def select(self, profile: WorkloadProfile) -> ComputeStrategy[InputT, OutputT]:
        """Deterministically select a strategy for ``profile``, failing closed if unavailable."""
        _validate_profile(profile)
        if profile.preferred_name is not None:
            chosen = self.get(profile.preferred_name)
            if profile.preferred_kind is not None and chosen.kind != profile.preferred_kind:
                raise ComputeStrategyError(
                    f"Strategy {chosen.name!r} has kind {chosen.kind!r}, "
                    f"expected {profile.preferred_kind!r}"
                )
            return chosen

        target_kind = select_strategy_kind(profile)
        candidates = self.list_strategies(kind=target_kind)
        if not candidates:
            raise UnknownStrategyError(f"No compute strategy registered for kind {target_kind!r}")
        return candidates[0]

    def execute(self, profile: WorkloadProfile, request: InputT) -> OutputT:
        """Select the strategy for ``profile`` and execute ``request``."""
        return self.select(profile).execute(request)
