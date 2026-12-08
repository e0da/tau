"""Executable explicit-state model verification for model-0006-agent-mail."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, replace

# Small scope: two agents, at most three messages in flight, at most one fail-open fault.
MESSAGES = 3
FAULTS = 1


@dataclass(frozen=True, slots=True)
class Protocol:
    """The protocol's choices; each seeded bug flips exactly one."""

    level: bool = True  # the listener fires on unread files, not on a one-shot ping
    steer: bool = True  # the listener stays armed while the agent is busy
    watchdog: bool = True  # an armed listener times out and checks the peer's heartbeat


@dataclass(frozen=True, slots=True)
class Agent:
    busy: bool
    armed: bool
    unread: int
    pinged: bool = False


@dataclass(frozen=True, slots=True)
class State:
    agents: tuple[Agent, Agent]
    budget: int = MESSAGES
    faults: int = FAULTS
    alarm: bool = False
    stale_work: bool = False  # a busy agent worked while it had unread mail


INITIAL = State(
    agents=(Agent(busy=True, armed=True, unread=0), Agent(busy=True, armed=True, unread=0))
)


def _with(state: State, i: int, agent: Agent) -> State:
    agents = (agent, state.agents[1]) if i == 0 else (state.agents[0], agent)
    return replace(state, agents=agents)


def _fires(p: Protocol, a: Agent) -> bool:
    return a.armed and (a.unread > 0 if p.level else a.pinged)


def _steps(p: Protocol, s: State) -> list[State]:  # noqa: C901 - one branch per protocol step
    out: list[State] = []
    for i in (0, 1):
        a, b = s.agents[i], s.agents[1 - i]
        if a.busy and s.budget > 0:  # send: write a file into the peer's inbox
            peer = replace(b, unread=b.unread + 1, pinged=b.pinged or b.armed)
            out.append(replace(_with(s, 1 - i, peer), budget=s.budget - 1))
        if _fires(p, a):  # the listener exits; the agent wakes or is steered, and reads its inbox
            out.append(_with(s, i, Agent(busy=True, armed=False, unread=0)))
        if p.steer and a.busy and not a.armed:  # re-arm the listener before any more work
            out.append(_with(s, i, replace(a, armed=True)))
        if (
            a.busy and (a.armed or not p.steer) and not _fires(p, a)
        ):  # work; mail lands at tool boundary
            out.append(replace(s, stale_work=s.stale_work or a.unread > 0))
        if a.busy and (a.unread == 0 or not p.level):  # go idle: the gate re-arms and re-checks
            out.append(_with(s, i, replace(a, busy=False, armed=True)))
        if a.busy and s.faults > 0:  # fail open: idle without a listener
            out.append(
                replace(_with(s, i, replace(a, busy=False, armed=False)), faults=s.faults - 1)
            )
        if p.watchdog and a.armed and not a.busy:  # heartbeat timeout wakes the agent
            out.append(_with(s, i, replace(a, busy=True, armed=p.steer)))
        if p.watchdog and a.busy and not b.busy and not b.armed and b.unread > 0:
            out.append(replace(s, alarm=True))  # stale peer heartbeat: tell the human
    return out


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
    """Reachable states from which no settled state is reachable: work silently stops."""
    seen, edges = _explore(p)
    can_settle = {s for s in seen if _settled(s)}
    changed = True
    while changed:
        grown = {s for s in seen - can_settle if any(t in can_settle for t in edges[s])}
        can_settle |= grown
        changed = bool(grown)
    return seen - can_settle


def test_model_mail_never_silently_stops() -> None:
    """Prove every reachable state can still settle; each seeded bug leaves a stuck state."""
    assert not _stuck(Protocol())
    # Seeded bug: a one-shot ping misses mail that landed while the listener was down.
    assert _stuck(Protocol(level=False))
    # Seeded bug: without the heartbeat, a fail-open hook leaves mail unread forever.
    assert _stuck(Protocol(watchdog=False))


def test_model_mail_steers_a_busy_agent() -> None:
    """Prove no agent works past unread mail; an idle-only listener lets it (seeded bug)."""
    seen, _ = _explore(Protocol())
    assert not any(s.stale_work for s in seen)
    buggy, _ = _explore(Protocol(steer=False))
    assert any(s.stale_work for s in buggy)
