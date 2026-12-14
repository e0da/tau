"""Executable explicit-state model verification for model-0009-github-sensor."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, replace
from typing import Literal

# Small scope: one watched pull request, at most two changes on GitHub, one disconnect,
# one hook fault, and at most five events published in a run.
CHANGES = 2
DISCONNECTS = 1
HOOK_FAULTS = 1
EVENTS = 5


@dataclass(frozen=True, slots=True)
class Protocol:
    """The sensor's and the hook's choices; each seeded defect flips exactly one."""

    reconcile_on_attach: bool = True  # re-read GitHub after every (re)attach
    reconcile_interval: bool = True  # re-read GitHub on a fixed interval
    dedupe_by_key: bool = True  # a member dedupes on (object, version), not on event id
    act_on_newest: bool = True  # the agent works on the newest head it was told, not the last
    stamp_visibility: bool = True  # each event carries its repo's visibility
    fail_closed_on_unknown: bool = True  # an unknown visibility is refused, never public
    fail_open: bool = True  # a hook whose bus read fails allows the turn


@dataclass(frozen=True, slots=True)
class State:
    github: int = 0  # the object's current version (its head, for a pull request)
    attached: bool = True  # the event stream is connected
    cache: int = 0  # the version the cache holds
    inflight: tuple[tuple[int, int], ...] = ()  # (event id, version), not yet delivered
    next_id: int = 0
    taken: frozenset[int] = frozenset()  # dedupe keys the member has taken
    injected: tuple[int, ...] = ()  # versions injected into the agent's turn, in order
    agent_head: int = -1  # the head the agent works on
    told_max: int = -1  # the newest head the agent was told
    blocked: bool = False  # the agent's turn can't proceed
    disconnects: int = DISCONNECTS
    hook_faults: int = HOOK_FAULTS
    stale_act: bool = False  # the agent worked on an older head than it was told
    leaked: bool = False  # a private repo's event reached a public topic


def _publish(s: State, version: int) -> State:
    if s.next_id >= EVENTS:
        return s
    return replace(s, inflight=(*s.inflight, (s.next_id, version)), next_id=s.next_id + 1)


def _reconcile(s: State) -> State:
    """A level read: the cache takes GitHub's current version and publishes it."""
    return _publish(replace(s, cache=s.github), s.github)


def _deliver(p: Protocol, s: State, i: int) -> State:
    event_id, version = s.inflight[i]
    rest = s.inflight[:i] + s.inflight[i + 1 :]
    key = version if p.dedupe_by_key else event_id
    if key in s.taken:
        return replace(s, inflight=rest)
    head = max(s.agent_head, version) if p.act_on_newest else version
    return replace(
        s,
        inflight=rest,
        taken=s.taken | {key},
        injected=(*s.injected, version),
        agent_head=head,
        told_max=max(s.told_max, version),
    )


def _steps(p: Protocol, s: State) -> list[State]:  # noqa: C901 - one branch per protocol step
    if s.blocked:
        return []
    out: list[State] = []
    if s.github < CHANGES:  # a change on GitHub; an edge event only if the stream is up
        changed = replace(s, github=s.github + 1)
        out.append(_publish(changed, changed.github) if s.attached else changed)
    if s.attached and s.disconnects > 0:  # the stream breaks; events meanwhile are lost
        out.append(replace(s, attached=False, disconnects=s.disconnects - 1))
    if not s.attached:  # reattach
        attached = replace(s, attached=True)
        out.append(_reconcile(attached) if p.reconcile_on_attach else attached)
    if p.reconcile_interval and s.cache != s.github:  # interval tick: level read
        out.append(_reconcile(s))
    for i, (_, version) in enumerate(s.inflight):  # delivery, in any order
        delivered = _deliver(p, s, i)
        cached = replace(delivered, cache=max(delivered.cache, version))
        out.append(cached)
    if s.agent_head >= 0:  # the agent works on its head
        out.append(replace(s, stale_act=s.stale_act or s.agent_head < s.told_max))
    if s.hook_faults > 0:  # the hook's bus read fails
        faulted = replace(s, hook_faults=s.hook_faults - 1)
        out.append(faulted if p.fail_open else replace(faulted, blocked=True))
    return out


def _explore(p: Protocol) -> tuple[set[State], dict[State, list[State]]]:
    initial = State()
    seen: set[State] = {initial}
    edges: dict[State, list[State]] = {}
    queue: deque[State] = deque([initial])
    while queue:
        s = queue.popleft()
        edges[s] = _steps(p, s)
        for t in edges[s]:
            if t not in seen:
                seen.add(t)
                queue.append(t)
    return seen, edges


def _stuck(p: Protocol) -> set[State]:
    """Reachable states from which the cache can never again match GitHub."""
    seen, edges = _explore(p)
    fresh = {s for s in seen if s.cache == s.github and not s.blocked}
    changed = True
    while changed:
        grown = {s for s in seen - fresh if any(t in fresh for t in edges[s])}
        fresh |= grown
        changed = bool(grown)
    return seen - fresh


def test_model_sensor_loses_no_change() -> None:
    """Prove the cache can always catch up with GitHub; without any reconcile it can't."""
    assert not _stuck(Protocol())
    # The interval alone still catches up: the reconcile on attach only cuts latency.
    assert not _stuck(Protocol(reconcile_on_attach=False))
    # Seeded defect: edge events only. A change during a disconnect is never seen.
    assert _stuck(Protocol(reconcile_on_attach=False, reconcile_interval=False))


def test_model_sensor_injects_each_version_at_most_once() -> None:
    """Prove a member never injects one version twice; deduping on event id does (seeded)."""
    seen, _ = _explore(Protocol())
    assert all(len(s.injected) == len(set(s.injected)) for s in seen)
    buggy, _ = _explore(Protocol(dedupe_by_key=False))
    assert any(len(s.injected) != len(set(s.injected)) for s in buggy)


def test_model_sensor_never_acts_on_a_stale_head() -> None:
    """Prove the agent never works on an older head than it was told; last-wins does (seeded)."""
    seen, _ = _explore(Protocol())
    assert not any(s.stale_act for s in seen)
    buggy, _ = _explore(Protocol(act_on_newest=False))
    assert any(s.stale_act for s in buggy)


def test_model_hook_fault_never_blocks_a_turn() -> None:
    """Prove a failed hook read never blocks the turn; failing closed does (seeded)."""
    seen, _ = _explore(Protocol())
    assert not any(s.blocked for s in seen)
    buggy, _ = _explore(Protocol(fail_open=False))
    assert any(s.blocked for s in buggy)


Visibility = Literal["private", "public"] | None  # None: unknown or unstamped


def _topic(p: Protocol, visibility: Visibility) -> str | None:
    """The topic an event goes to; None means the event is refused, never published."""
    if not p.stamp_visibility:
        return "public"
    if visibility is None:
        return None if p.fail_closed_on_unknown else "public"
    return visibility


def test_model_private_events_never_reach_a_public_topic() -> None:
    """Prove only a known-public event reaches a public topic; each seeded defect leaks."""
    assert _topic(Protocol(), "private") == "private"
    assert _topic(Protocol(), "public") == "public"
    assert _topic(Protocol(), None) is None
    # Seeded defect: unstamped events go to the public topic.
    assert _topic(Protocol(stamp_visibility=False), "private") == "public"
    # Seeded defect: an unknown visibility defaults to public.
    assert _topic(Protocol(fail_closed_on_unknown=False), None) == "public"
