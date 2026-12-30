"""Executable explicit-state model verification for model-0006-agent-mail."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, replace
from enum import StrEnum

MESSAGES = 2
FAULTS = 1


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
    illegal_wake: bool = False
    premature_drain: bool = False


INITIAL = State(
    agents=(
        Agent(
            binding=Binding("codex", "thread-0", "sock-0"),
            status=EndpointStatus.ACTIVE,
            phase=BridgePhase.ARMED,
            unread=0,
        ),
        Agent(
            binding=Binding("codex", "thread-1", "sock-1"),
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


def _watcher_exited_steps(p: Protocol, s: State, i: int, a: Agent) -> list[State]:
    if a.status is EndpointStatus.IDLE:
        woken = replace(a, status=EndpointStatus.ACTIVE, phase=BridgePhase.HARNESS_NOTIFIED)
        return [_with(s, i, woken)]
    if a.status is EndpointStatus.ACTIVE:
        steered = replace(a, phase=BridgePhase.HARNESS_NOTIFIED)
        stale = replace(a, status=EndpointStatus.IDLE)
        return [_with(s, i, steered), _with(s, i, stale)]
    if p.strict_not_loaded:
        return [replace(s, alarm=True)]
    illegal = replace(a, status=EndpointStatus.ACTIVE, phase=BridgePhase.HARNESS_NOTIFIED)
    return [replace(_with(s, i, illegal), illegal_wake=True)]


def _bridge_steps(p: Protocol, s: State, i: int, a: Agent) -> list[State]:
    out: list[State] = []
    if _watcher_fires(p, a):
        if p.split_fire:
            out.append(_with(s, i, replace(a, phase=BridgePhase.WATCHER_EXITED)))
        else:
            collapsed = replace(
                a, status=EndpointStatus.ACTIVE, phase=BridgePhase.UNARMED, unread=0, pinged=False
            )
            out.append(replace(_with(s, i, collapsed), premature_drain=True))
    if a.phase is BridgePhase.WATCHER_EXITED:
        out.extend(_watcher_exited_steps(p, s, i, a))
    if a.phase is BridgePhase.HARNESS_NOTIFIED:
        out.append(_with(s, i, replace(a, phase=BridgePhase.UNARMED, unread=0, pinged=False)))
    if p.steer and a.status is EndpointStatus.ACTIVE and a.phase is BridgePhase.UNARMED:
        out.append(_with(s, i, replace(a, phase=BridgePhase.ARMED)))
    return out


def _agent_steps(p: Protocol, s: State, i: int, a: Agent, b: Agent) -> list[State]:
    out = _bridge_steps(p, s, i, a)
    if a.status is EndpointStatus.ACTIVE and s.budget > 0:
        peer = replace(b, unread=b.unread + 1, pinged=b.pinged or b.phase is BridgePhase.ARMED)
        out.append(replace(_with(s, 1 - i, peer), budget=s.budget - 1))
    if (
        a.status is EndpointStatus.ACTIVE
        and (a.phase is BridgePhase.ARMED or not p.steer)
        and not _watcher_fires(p, a)
    ):
        out.append(replace(s, stale_work=s.stale_work or a.unread > 0))
    if a.status is EndpointStatus.ACTIVE and (a.unread == 0 or not p.level):
        out.append(_with(s, i, replace(a, status=EndpointStatus.IDLE, phase=BridgePhase.ARMED)))
    if a.status is EndpointStatus.ACTIVE and s.faults > 0:
        out.append(
            replace(
                _with(s, i, replace(a, status=EndpointStatus.IDLE, phase=BridgePhase.UNARMED)),
                faults=s.faults - 1,
            )
        )
        out.append(
            replace(_with(s, i, replace(a, status=EndpointStatus.NOT_LOADED)), faults=s.faults - 1)
        )
        out.append(
            replace(_with(s, i, replace(a, status=EndpointStatus.UNAVAILABLE)), faults=s.faults - 1)
        )
    if p.watchdog and a.phase is BridgePhase.ARMED and a.status is EndpointStatus.IDLE:
        next_phase = BridgePhase.ARMED if p.steer else BridgePhase.UNARMED
        out.append(_with(s, i, replace(a, status=EndpointStatus.ACTIVE, phase=next_phase)))
    peer_stuck = b.unread > 0 and (
        (b.status is EndpointStatus.IDLE and b.phase is BridgePhase.UNARMED)
        or b.status in (EndpointStatus.NOT_LOADED, EndpointStatus.UNAVAILABLE)
    )
    if p.watchdog and a.status is EndpointStatus.ACTIVE and peer_stuck:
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


def _assert_not_loaded_refused(agent: Agent, nxt_agent: Agent, alarmed: bool) -> None:
    assert nxt_agent.phase is not BridgePhase.HARNESS_NOTIFIED
    assert nxt_agent.status is not EndpointStatus.ACTIVE
    if alarmed:
        assert nxt_agent.unread >= agent.unread


def test_model_not_loaded_never_transitions_to_turn_start() -> None:
    """notLoaded/unavailable never transitions to turn/start or default-daemon substitution."""
    seen, edges = _explore(Protocol())
    assert not any(s.illegal_wake for s in seen)
    blocked = (EndpointStatus.NOT_LOADED, EndpointStatus.UNAVAILABLE)
    candidates = [
        (state, i, agent)
        for state in seen
        for i, agent in enumerate(state.agents)
        if agent.phase is BridgePhase.WATCHER_EXITED and agent.status in blocked
    ]
    for state, i, agent in candidates:
        for nxt in edges[state]:
            _assert_not_loaded_refused(agent, nxt.agents[i], nxt.alarm)
    buggy, _ = _explore(Protocol(strict_not_loaded=False))
    assert any(s.illegal_wake for s in buggy)


def test_model_watcher_exit_never_marks_drained_or_woken() -> None:
    """Watcher exit alone preserves unread mail and never skips native wake/steer acceptance."""
    seen, edges = _explore(Protocol())
    assert not any(s.premature_drain for s in seen)
    for state in seen:
        for i, agent in enumerate(state.agents):
            if _watcher_fires(Protocol(), agent):
                exited = [
                    nxt.agents[i]
                    for nxt in edges[state]
                    if nxt.agents[i].phase is BridgePhase.WATCHER_EXITED
                ]
                assert exited
                assert all(
                    after.unread == agent.unread and after.status is agent.status
                    for after in exited
                )
    buggy, _ = _explore(Protocol(split_fire=False))
    assert any(s.premature_drain for s in buggy)
