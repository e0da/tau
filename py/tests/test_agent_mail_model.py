"""Executable explicit-state model verification for model-0006-agent-mail."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, replace
from enum import StrEnum

MESSAGES = 2
FAULTS = 1
DEFAULT_ENDPOINT = "sock-default"


class EndpointStatus(StrEnum):
    ACTIVE = "active"
    IDLE = "idle"
    NOT_LOADED = "notLoaded"
    UNAVAILABLE = "unavailable"


class BridgePhase(StrEnum):
    ARMED = "armed"
    WATCHER_EXITED = "watcher_exited"
    HARNESS_NOTIFIED = "harness_notified"
    UNARMED = "unarmed"


@dataclass(frozen=True, slots=True)
class Binding:
    """Owning-endpoint binding: member -> (harness, session/thread, owning_endpoint)."""

    harness: str
    thread: str
    owning_endpoint: str


@dataclass(frozen=True, slots=True)
class Protocol:
    """Protocol choices; each seeded bug flips exactly one."""

    level: bool = True
    steer: bool = True
    watchdog: bool = True
    strict_not_loaded: bool = True
    split_fire: bool = True


@dataclass(frozen=True, slots=True)
class Agent:
    binding: Binding
    loaded_on: str | None
    status: EndpointStatus
    phase: BridgePhase
    unread: int
    pinged: bool = False


@dataclass(frozen=True, slots=True)
class State:
    agents: tuple[Agent, Agent]
    budget: int = MESSAGES
    faults: int = FAULTS
    alarm: bool = False
    stale_work: bool = False


INITIAL = State(
    agents=(
        Agent(
            binding=Binding("codex", "thread-0", "sock-0"),
            loaded_on="sock-0",
            status=EndpointStatus.ACTIVE,
            phase=BridgePhase.ARMED,
            unread=0,
        ),
        Agent(
            binding=Binding("codex", "thread-1", "sock-1"),
            loaded_on="sock-1",
            status=EndpointStatus.ACTIVE,
            phase=BridgePhase.ARMED,
            unread=0,
        ),
    )
)


def _with(state: State, i: int, agent: Agent) -> State:
    agents = (agent, state.agents[1]) if i == 0 else (state.agents[0], agent)
    return replace(state, agents=agents)


def _watcher_fires(p: Protocol, a: Agent) -> bool:
    return a.phase is BridgePhase.ARMED and (a.unread > 0 if p.level else a.pinged)


def _is_owned_loaded(a: Agent) -> bool:
    return a.loaded_on == a.binding.owning_endpoint and a.status in (
        EndpointStatus.ACTIVE,
        EndpointStatus.IDLE,
    )


def _watcher_exited_steps(p: Protocol, s: State, i: int, a: Agent) -> list[State]:
    if _is_owned_loaded(a) and a.status is EndpointStatus.IDLE:
        woken = replace(a, status=EndpointStatus.ACTIVE, phase=BridgePhase.HARNESS_NOTIFIED)
        return [_with(s, i, woken)]
    if _is_owned_loaded(a) and a.status is EndpointStatus.ACTIVE:
        steered = replace(a, phase=BridgePhase.HARNESS_NOTIFIED)
        stale = replace(a, status=EndpointStatus.IDLE)
        return [_with(s, i, steered), _with(s, i, stale)]
    if p.strict_not_loaded:
        return [replace(s, alarm=True)]
    substituted = replace(
        a,
        loaded_on=DEFAULT_ENDPOINT,
        status=EndpointStatus.ACTIVE,
        phase=BridgePhase.HARNESS_NOTIFIED,
    )
    return [_with(s, i, substituted)]


def _bridge_steps(p: Protocol, s: State, i: int, a: Agent) -> list[State]:
    out: list[State] = []
    if _watcher_fires(p, a):
        if p.split_fire:
            out.append(_with(s, i, replace(a, phase=BridgePhase.WATCHER_EXITED)))
        else:
            collapsed = replace(
                a, status=EndpointStatus.ACTIVE, phase=BridgePhase.UNARMED, unread=0, pinged=False
            )
            out.append(_with(s, i, collapsed))
    if a.phase is BridgePhase.WATCHER_EXITED:
        out.extend(_watcher_exited_steps(p, s, i, a))
    if a.phase is BridgePhase.HARNESS_NOTIFIED:
        out.append(_with(s, i, replace(a, phase=BridgePhase.UNARMED, unread=0, pinged=False)))
    if (
        p.steer
        and _is_owned_loaded(a)
        and a.status is EndpointStatus.ACTIVE
        and a.phase is BridgePhase.UNARMED
    ):
        out.append(_with(s, i, replace(a, phase=BridgePhase.ARMED)))
    return out


def _fault_steps(s: State, i: int, a: Agent) -> list[State]:
    if s.faults <= 0 or a.status not in (EndpointStatus.ACTIVE, EndpointStatus.IDLE):
        return []
    out = [
        replace(
            _with(s, i, replace(a, status=EndpointStatus.NOT_LOADED, loaded_on=DEFAULT_ENDPOINT)),
            faults=s.faults - 1,
        ),
        replace(
            _with(s, i, replace(a, status=EndpointStatus.UNAVAILABLE, loaded_on=None)),
            faults=s.faults - 1,
        ),
    ]
    if a.status is EndpointStatus.ACTIVE:
        out.append(
            replace(
                _with(s, i, replace(a, status=EndpointStatus.IDLE, phase=BridgePhase.UNARMED)),
                faults=s.faults - 1,
            )
        )
    return out


def _agent_steps(p: Protocol, s: State, i: int, a: Agent, b: Agent) -> list[State]:
    out = _bridge_steps(p, s, i, a) + _fault_steps(s, i, a)
    if _is_owned_loaded(a) and a.status is EndpointStatus.ACTIVE and s.budget > 0:
        peer = replace(b, unread=b.unread + 1, pinged=b.pinged or b.phase is BridgePhase.ARMED)
        out.append(replace(_with(s, 1 - i, peer), budget=s.budget - 1))
    if (
        _is_owned_loaded(a)
        and a.status is EndpointStatus.ACTIVE
        and (a.phase is BridgePhase.ARMED or not p.steer)
        and not _watcher_fires(p, a)
    ):
        out.append(replace(s, stale_work=s.stale_work or a.unread > 0))
    if _is_owned_loaded(a) and a.status is EndpointStatus.ACTIVE and (a.unread == 0 or not p.level):
        out.append(_with(s, i, replace(a, status=EndpointStatus.IDLE, phase=BridgePhase.ARMED)))
    if (
        p.watchdog
        and a.phase is BridgePhase.ARMED
        and _is_owned_loaded(a)
        and a.status is EndpointStatus.IDLE
    ):
        next_phase = BridgePhase.ARMED if p.steer else BridgePhase.UNARMED
        out.append(_with(s, i, replace(a, status=EndpointStatus.ACTIVE, phase=next_phase)))
    peer_stuck = b.unread > 0 and (
        (b.status is EndpointStatus.IDLE and b.phase is BridgePhase.UNARMED)
        or not _is_owned_loaded(b)
    )
    if p.watchdog and _is_owned_loaded(a) and a.status is EndpointStatus.ACTIVE and peer_stuck:
        out.append(replace(s, alarm=True))
    return out


def _steps(p: Protocol, s: State) -> list[State]:
    return [nxt for i in (0, 1) for nxt in _agent_steps(p, s, i, s.agents[i], s.agents[1 - i])]


def _explore(p: Protocol) -> tuple[set[State], dict[State, list[State]]]:
    seen: set[State] = {INITIAL}
    edges: dict[State, list[State]] = {}
    queue: deque[State] = deque([INITIAL])
    while queue:
        s = queue.popleft()
        edges[s] = _steps(p, s)
        for t in edges[s]:
            if t not in seen:
                seen.add(t)
                queue.append(t)
    return seen, edges


def _settled(s: State) -> bool:
    return s.alarm or all(a.unread == 0 for a in s.agents)


def _stuck(p: Protocol) -> set[State]:
    seen, edges = _explore(p)
    can_settle = {s for s in seen if _settled(s)}
    changed = True
    while changed:
        grown = {s for s in seen - can_settle if any(t in can_settle for t in edges[s])}
        can_settle |= grown
        changed = bool(grown)
    return seen - can_settle


def _not_loaded_violations(
    seen: set[State], edges: dict[State, list[State]]
) -> tuple[int, list[tuple[State, State]]]:
    candidates = [
        (state, i, agent)
        for state in seen
        for i, agent in enumerate(state.agents)
        if agent.phase is BridgePhase.WATCHER_EXITED and not _is_owned_loaded(agent)
    ]
    violations = [
        (state, nxt)
        for state, i, agent in candidates
        for nxt in edges[state]
        if nxt.agents[i].phase is BridgePhase.HARNESS_NOTIFIED
        or nxt.agents[i].status is EndpointStatus.ACTIVE
        or (nxt.alarm and nxt.agents[i].unread < agent.unread)
    ]
    return len(candidates), violations


def _premature_drain_violations(
    p: Protocol, seen: set[State], edges: dict[State, list[State]]
) -> tuple[int, list[tuple[State, State]]]:
    firing = [
        (state, i, agent)
        for state in seen
        for i, agent in enumerate(state.agents)
        if _watcher_fires(p, agent)
    ]
    violations = [
        (state, nxt)
        for state, i, agent in firing
        for nxt in edges[state]
        if nxt.agents[i].phase is BridgePhase.UNARMED and nxt.agents[i].unread < agent.unread
    ]
    return len(firing), violations


def test_model_mail_never_silently_stops() -> None:
    """Every reachable state can still settle; each seeded bug leaves a stuck state."""
    assert not _stuck(Protocol())
    assert _stuck(Protocol(level=False))
    assert _stuck(Protocol(watchdog=False))


def test_model_mail_steers_a_busy_agent() -> None:
    """No active agent works past unread mail; an idle-only watcher lets it (seeded bug)."""
    seen, _ = _explore(Protocol())
    assert not any(s.stale_work for s in seen)
    buggy, _ = _explore(Protocol(steer=False))
    assert any(s.stale_work for s in buggy)


def test_model_not_loaded_never_transitions_to_turn_start() -> None:
    """notLoaded/unavailable never transitions to turn/start or default-daemon substitution."""
    candidates, violations = _not_loaded_violations(*_explore(Protocol()))
    assert candidates > 0
    assert violations == []

    buggy_candidates, buggy_violations = _not_loaded_violations(
        *_explore(Protocol(strict_not_loaded=False))
    )
    assert buggy_candidates > 0
    assert buggy_violations


def test_model_watcher_exit_never_marks_drained_or_woken() -> None:
    """Watcher exit alone preserves unread mail and never skips native wake/steer acceptance."""
    clean = Protocol()
    firing, violations = _premature_drain_violations(clean, *_explore(clean))
    assert firing > 0
    assert violations == []

    buggy = Protocol(split_fire=False)
    buggy_firing, buggy_violations = _premature_drain_violations(buggy, *_explore(buggy))
    assert buggy_firing > 0
    assert buggy_violations
