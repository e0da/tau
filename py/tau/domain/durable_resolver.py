"""Pure domain state machine for outside-in durable resolution and signal-join fan-in (#675).

Implements Model 0025 (``models/0025_durable_resolver/spec.qnt``):
  - Node states: Pending, Waiting, Ready, Resolved, Failed
  - Outside-in demand propagation (lazy) vs. proactive activation (eager)
  - Level-triggered signal-join fan-in dependencies
  - Bounded recurrence loops (review -> fixup -> re-verify) with epoch bumps
  - Crash-safe journal replay and duplicate signal/wake idempotency
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum


class DurableResolverError(ValueError):
    """Raised when a resolver graph definition or transition violates domain invariants."""


class NodeState(StrEnum):
    """Lifecycle states of a node in the durable resolver."""

    PENDING = "Pending"
    WAITING = "Waiting"
    READY = "Ready"
    RESOLVED = "Resolved"
    FAILED = "Failed"


class SchedulingMode(StrEnum):
    """Scheduling policy for activating Pending nodes."""

    EAGER = "eager"
    LAZY = "lazy"


class SignalKind(StrEnum):
    """Durable signal kinds persisted in the journal or delivered as level-triggered wakes."""

    DEMAND = "demand"
    RESOLVED = "resolved"
    FAILED = "failed"
    REWORK_REQUESTED = "rework_requested"
    WAKE = "wake"


@dataclass(frozen=True)
class NodeSpec:
    """Static declaration of a resolver node and its join dependencies."""

    node_id: str
    dependencies: frozenset[str] = frozenset()
    max_recurrence: int = 2


@dataclass(frozen=True)
class DurableSignal:
    """Immutable signal persisted to the durable journal or received as a wake hint."""

    signal_id: str
    node_id: str
    kind: SignalKind
    epoch: int = 0
    payload: str = ""


@dataclass(frozen=True)
class NodeSnapshot:
    """Pure snapshot of a single node's current resolution state."""

    node_id: str
    state: NodeState = NodeState.PENDING
    epoch: int = 0
    recurrence_count: int = 0
    demanded: bool = False
    last_payload: str = ""


@dataclass(frozen=True)
class ResolverState:
    """Immutable aggregate state of an outside-in durable resolver."""

    specs: dict[str, NodeSpec]
    nodes: dict[str, NodeSnapshot]
    mode: SchedulingMode
    journal: tuple[DurableSignal, ...] = ()
    applied_signal_ids: frozenset[str] = frozenset()
    effects_emitted: tuple[str, ...] = ()


def _check_acyclic(spec_map: dict[str, NodeSpec]) -> None:
    in_degree = {node_id: len(spec.dependencies) for node_id, spec in spec_map.items()}
    dependents: dict[str, list[str]] = {node_id: [] for node_id in spec_map}
    for node_id, spec in spec_map.items():
        for dep in spec.dependencies:
            dependents[dep].append(node_id)

    queue = [node_id for node_id, deg in in_degree.items() if deg == 0]
    visited = 0
    while queue:
        current = queue.pop()
        visited += 1
        for dependent in dependents[current]:
            in_degree[dependent] -= 1
            if in_degree[dependent] == 0:
                queue.append(dependent)

    if visited != len(spec_map):
        cycle_nodes = sorted(node_id for node_id, deg in in_degree.items() if deg > 0)
        raise DurableResolverError(f"Dependency cycle detected involving: {cycle_nodes}")


def _validate_specs(specs: Iterable[NodeSpec]) -> dict[str, NodeSpec]:
    spec_map: dict[str, NodeSpec] = {}
    for spec in specs:
        cleaned_id = spec.node_id.strip()
        if not cleaned_id or cleaned_id != spec.node_id:
            raise DurableResolverError(f"Invalid node_id: {spec.node_id!r}")
        if cleaned_id in spec_map:
            raise DurableResolverError(f"Duplicate node_id: {cleaned_id!r}")
        if spec.max_recurrence < 0:
            raise DurableResolverError(
                f"Node {cleaned_id!r} max_recurrence must be >= 0, got {spec.max_recurrence}"
            )
        if cleaned_id in spec.dependencies:
            raise DurableResolverError(f"Node {cleaned_id!r} cannot directly depend on itself")
        spec_map[cleaned_id] = spec

    for node_id, spec in spec_map.items():
        missing = sorted(spec.dependencies - spec_map.keys())
        if missing:
            raise DurableResolverError(
                f"Node {node_id!r} references unknown dependencies: {missing}"
            )
    _check_acyclic(spec_map)
    return spec_map


def create_resolver(
    specs: Iterable[NodeSpec],
    *,
    mode: SchedulingMode = SchedulingMode.LAZY,
) -> ResolverState:
    """Initialize a fresh durable resolver in Pending state for every node."""
    spec_map = _validate_specs(specs)
    nodes = {node_id: NodeSnapshot(node_id=node_id) for node_id in spec_map}
    return ResolverState(specs=spec_map, nodes=nodes, mode=mode)


def _require_node(state: ResolverState, node_id: str) -> NodeSnapshot:
    snap = state.nodes.get(node_id)
    if snap is None:
        raise DurableResolverError(f"Unknown node_id: {node_id!r}")
    return snap


def _all_deps_resolved(
    specs: dict[str, NodeSpec],
    nodes: dict[str, NodeSnapshot],
    node_id: str,
) -> bool:
    return all(nodes[dep].state is NodeState.RESOLVED for dep in specs[node_id].dependencies)


def _transitive_dependencies(specs: dict[str, NodeSpec], node_id: str) -> set[str]:
    visited: set[str] = set()
    stack = [node_id]
    while stack:
        current = stack.pop()
        if current in visited:
            continue
        visited.add(current)
        stack.extend(specs[current].dependencies - visited)
    return visited


def _downstream_dependents(specs: dict[str, NodeSpec], node_id: str) -> set[str]:
    visited: set[str] = set()
    stack = [node_id]
    while stack:
        current = stack.pop()
        for candidate_id, spec in specs.items():
            if current in spec.dependencies and candidate_id not in visited:
                visited.add(candidate_id)
                stack.append(candidate_id)
    return visited


def _invalidate_downstream(
    specs: dict[str, NodeSpec],
    nodes: dict[str, NodeSnapshot],
    node_id: str,
) -> None:
    """Reset non-Pending downstream dependents to Waiting with bumped epochs."""
    for dep_id in _downstream_dependents(specs, node_id):
        dep_snap = nodes[dep_id]
        if dep_snap.state is not NodeState.PENDING:
            nodes[dep_id] = replace(
                dep_snap,
                state=NodeState.WAITING,
                epoch=dep_snap.epoch + 1,
            )


def _promote_waiting_joins(
    specs: dict[str, NodeSpec],
    nodes: dict[str, NodeSnapshot],
    *,
    mode: SchedulingMode,
) -> dict[str, NodeSnapshot]:
    updated = dict(nodes)
    for node_id, snap in nodes.items():
        if snap.state is not NodeState.WAITING:
            continue
        if mode is SchedulingMode.LAZY and not snap.demanded:
            continue
        if _all_deps_resolved(specs, updated, node_id):
            updated[node_id] = replace(snap, state=NodeState.READY)
    return updated


def demand_node(state: ResolverState, node_id: str) -> ResolverState:
    """Propagate outside-in demand from ``node_id`` to its transitive dependencies."""
    _require_node(state, node_id)
    closure = _transitive_dependencies(state.specs, node_id)
    updated_nodes = dict(state.nodes)
    for target_id in closure:
        snap = updated_nodes[target_id]
        if snap.state is NodeState.PENDING:
            next_state = (
                NodeState.READY
                if _all_deps_resolved(state.specs, updated_nodes, target_id)
                else NodeState.WAITING
            )
            updated_nodes[target_id] = replace(snap, demanded=True, state=next_state)
        elif not snap.demanded:
            updated_nodes[target_id] = replace(snap, demanded=True)
    updated_nodes = _promote_waiting_joins(state.specs, updated_nodes, mode=state.mode)
    return replace(state, nodes=updated_nodes)


def schedule_eager(state: ResolverState) -> ResolverState:
    """Activate Pending nodes proactively when running in EAGER mode; no-op in LAZY mode."""
    if state.mode is SchedulingMode.LAZY:
        return state
    updated_nodes = dict(state.nodes)
    for node_id, snap in state.nodes.items():
        if snap.state is NodeState.PENDING:
            next_state = (
                NodeState.READY
                if _all_deps_resolved(state.specs, updated_nodes, node_id)
                else NodeState.WAITING
            )
            updated_nodes[node_id] = replace(snap, state=next_state)
    updated_nodes = _promote_waiting_joins(state.specs, updated_nodes, mode=state.mode)
    return replace(state, nodes=updated_nodes)


def _apply_resolved_signal(
    state: ResolverState,
    snap: NodeSnapshot,
    signal: DurableSignal,
    *,
    next_journal: tuple[DurableSignal, ...],
    next_applied: frozenset[str],
) -> ResolverState:
    if state.mode is SchedulingMode.LAZY and not snap.demanded:
        raise DurableResolverError(
            f"Cannot resolve undemanded node {signal.node_id!r} in lazy mode"
        )
    if not _all_deps_resolved(state.specs, state.nodes, signal.node_id):
        raise DurableResolverError(
            f"Cannot resolve node {signal.node_id!r} with unresolved dependencies"
        )
    if snap.state is not NodeState.READY:
        raise DurableResolverError(
            f"Cannot resolve node {signal.node_id!r} from state {snap.state.value}"
        )
    updated_nodes = dict(state.nodes)
    updated_nodes[signal.node_id] = replace(
        snap,
        state=NodeState.RESOLVED,
        last_payload=signal.payload,
    )
    updated_nodes = _promote_waiting_joins(state.specs, updated_nodes, mode=state.mode)
    effect_key = f"{signal.node_id}@{snap.epoch}:resolved"
    return replace(
        state,
        nodes=updated_nodes,
        journal=next_journal,
        applied_signal_ids=next_applied,
        effects_emitted=(*state.effects_emitted, effect_key),
    )


def _apply_rework_signal(
    state: ResolverState,
    snap: NodeSnapshot,
    signal: DurableSignal,
    *,
    next_journal: tuple[DurableSignal, ...],
    next_applied: frozenset[str],
) -> ResolverState:
    if state.mode is SchedulingMode.LAZY and not snap.demanded:
        raise DurableResolverError(f"Cannot rework undemanded node {signal.node_id!r} in lazy mode")
    if snap.state is NodeState.FAILED:
        raise DurableResolverError(f"Cannot rework terminal Failed node {signal.node_id!r}")

    spec = state.specs[signal.node_id]
    updated_nodes = dict(state.nodes)
    if snap.recurrence_count >= spec.max_recurrence:
        updated_nodes[signal.node_id] = replace(
            snap,
            state=NodeState.FAILED,
            last_payload=signal.payload,
        )
        _invalidate_downstream(state.specs, updated_nodes, signal.node_id)
        return replace(
            state,
            nodes=updated_nodes,
            journal=next_journal,
            applied_signal_ids=next_applied,
        )

    rearmed_state = (
        NodeState.READY
        if _all_deps_resolved(state.specs, updated_nodes, signal.node_id)
        else NodeState.WAITING
    )
    updated_nodes[signal.node_id] = replace(
        snap,
        state=rearmed_state,
        epoch=snap.epoch + 1,
        recurrence_count=snap.recurrence_count + 1,
        last_payload=signal.payload,
    )
    _invalidate_downstream(state.specs, updated_nodes, signal.node_id)
    return replace(
        state,
        nodes=updated_nodes,
        journal=next_journal,
        applied_signal_ids=next_applied,
    )


def _apply_failed_signal(
    state: ResolverState,
    snap: NodeSnapshot,
    signal: DurableSignal,
    *,
    next_journal: tuple[DurableSignal, ...],
    next_applied: frozenset[str],
) -> ResolverState:
    if state.mode is SchedulingMode.LAZY and not snap.demanded:
        raise DurableResolverError(f"Cannot fail undemanded node {signal.node_id!r} in lazy mode")
    updated_nodes = dict(state.nodes)
    updated_nodes[signal.node_id] = replace(
        snap,
        state=NodeState.FAILED,
        last_payload=signal.payload,
    )
    _invalidate_downstream(state.specs, updated_nodes, signal.node_id)
    return replace(
        state,
        nodes=updated_nodes,
        journal=next_journal,
        applied_signal_ids=next_applied,
    )


def _validate_signal_envelope(signal: DurableSignal) -> None:
    if not signal.signal_id.strip():
        raise DurableResolverError(f"Invalid signal_id: {signal.signal_id!r}")
    if signal.epoch < 0:
        raise DurableResolverError(
            f"Signal {signal.signal_id!r} epoch must be >= 0, got {signal.epoch}"
        )


def apply_signal(state: ResolverState, signal: DurableSignal) -> ResolverState:
    """Apply a durable signal or wake hint to the resolver state idempotently."""
    _validate_signal_envelope(signal)
    snap = _require_node(state, signal.node_id)

    if signal.kind is SignalKind.WAKE:
        updated_nodes = _promote_waiting_joins(state.specs, state.nodes, mode=state.mode)
        return replace(state, nodes=updated_nodes)

    if signal.signal_id in state.applied_signal_ids or signal.epoch < snap.epoch:
        return state

    if signal.epoch > snap.epoch:
        raise DurableResolverError(
            f"Future epoch {signal.epoch} > current epoch {snap.epoch} for node {signal.node_id!r}"
        )

    next_journal = (*state.journal, signal)
    next_applied = state.applied_signal_ids | {signal.signal_id}

    if signal.kind is SignalKind.DEMAND:
        demanded_state = demand_node(state, signal.node_id)
        return replace(demanded_state, journal=next_journal, applied_signal_ids=next_applied)

    handlers = {
        SignalKind.RESOLVED: _apply_resolved_signal,
        SignalKind.REWORK_REQUESTED: _apply_rework_signal,
        SignalKind.FAILED: _apply_failed_signal,
    }
    return handlers[signal.kind](
        state,
        snap,
        signal,
        next_journal=next_journal,
        next_applied=next_applied,
    )


def replay_from_journal(
    specs: Iterable[NodeSpec],
    journal: Sequence[DurableSignal],
    *,
    mode: SchedulingMode = SchedulingMode.LAZY,
) -> ResolverState:
    """Reconstruct exact resolver state from scratch by replaying durable journal signals."""
    state = create_resolver(specs, mode=mode)
    if mode is SchedulingMode.EAGER:
        state = schedule_eager(state)
    for signal in journal:
        state = apply_signal(state, signal)
    return state


def ready_nodes(state: ResolverState) -> tuple[str, ...]:
    """Return sorted node IDs currently in Ready state."""
    return tuple(
        sorted(node_id for node_id, snap in state.nodes.items() if snap.state is NodeState.READY)
    )


def unresolved_dependencies(state: ResolverState, node_id: str) -> frozenset[str]:
    """Return the set of direct dependencies of ``node_id`` not yet Resolved."""
    _require_node(state, node_id)
    return frozenset(
        dep
        for dep in state.specs[node_id].dependencies
        if state.nodes[dep].state is not NodeState.RESOLVED
    )
