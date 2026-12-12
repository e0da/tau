from collections import deque
from dataclasses import dataclass, replace
from enum import Enum, auto
from typing import Literal


class Request(Enum):
    NONE = auto()
    QUEUED = auto()
    ACTIVE = auto()
    LOST = auto()


@dataclass(frozen=True, slots=True)
class Author:
    request: Request = Request.NONE
    declared: bool = False
    approved: bool = False


State = tuple[Author, Author]
INITIAL: State = (Author(), Author(approved=True))


def _edges(state: State) -> frozenset[int]:
    return frozenset(
        index
        for index, author in enumerate(state)
        if author.declared or author.request in (Request.QUEUED, Request.ACTIVE)
    )


def _busy(state: State) -> bool:
    return any(author.request is Request.ACTIVE for author in state)


def _idle_stalls(state: State, *, fresh: bool, queue_known: bool) -> frozenset[int]:
    if not fresh or not queue_known or _busy(state):
        return frozenset()
    return frozenset(
        index
        for index in _edges(state)
        if not state[index].approved and state[index].request is not Request.QUEUED
    )


def _redundant(state: State) -> frozenset[int]:
    return frozenset(index for index in _edges(state) if state[index].approved)


def _request_options(author: Author, *, lose: bool, bypass: bool) -> tuple[Author, ...]:
    if author.declared and author.approved:
        return (replace(author, declared=False),)
    changed_patch = (Author(),) if author.approved else ()
    if author.approved and not bypass:
        return changed_patch
    queued = tuple(
        replace(author, request=Request.QUEUED, declared=declared) for declared in (True, False)
    )
    lost = (replace(author, request=Request.LOST, declared=True),) if lose else ()
    return changed_patch + queued + lost


def _updates(author: Author, *, busy: bool, lose: bool, bypass: bool) -> tuple[Author, ...]:
    match author.request:
        case Request.NONE:
            return _request_options(author, lose=lose, bypass=bypass)
        case Request.QUEUED:
            return () if busy else (replace(author, request=Request.ACTIVE),)
        case Request.ACTIVE:
            return (replace(author, request=Request.NONE, approved=True),)
        case Request.LOST:
            return ()


def _explore(*, lose: bool, bypass: bool) -> dict[State, set[State]]:
    graph: dict[State, set[State]] = {}
    pending = deque([INITIAL])
    while pending:
        state = pending.popleft()
        if state in graph:
            continue
        first, second = state
        busy = _busy(state)
        successors = {
            (update, second) for update in _updates(first, busy=busy, lose=lose, bypass=bypass)
        }
        successors.update(
            (first, update) for update in _updates(second, busy=busy, lose=lose, bypass=bypass)
        )
        graph[state] = successors
        pending.extend(successors - graph.keys())
    return graph


def _unsettled(graph: dict[State, set[State]]) -> set[State]:
    can_settle = {state for state in graph if not _edges(state)}
    while grown := {state for state in graph.keys() - can_settle if graph[state] & can_settle}:
        can_settle.update(grown)
    return graph.keys() - can_settle


def _timed_out(target: Literal["peer", "external", "human"], age: int) -> bool:
    match target:
        case "peer":
            return age >= 300
        case "external":
            return age >= 900
        case "human":
            return False


Target = Literal["peer", "external", "human"]


def _findings(
    state: State,
    *,
    targets: tuple[Target, Target],
    ages: tuple[int, int],
    fresh: bool,
    queue_known: bool,
) -> frozenset[tuple[int, str]]:
    findings: set[tuple[int, str]] = set()
    for index in _idle_stalls(state, fresh=fresh, queue_known=queue_known):
        if targets[index] == "peer":
            findings.add((index, "I1"))
    for index in _redundant(state):
        findings.add((index, "I2"))
    for index in _edges(state):
        if _timed_out(targets[index], ages[index]):
            findings.add((index, "fallback"))
    return frozenset(findings)


def test_healthy_waits_can_settle_without_structural_findings() -> None:
    graph = _explore(lose=False, bypass=False)
    assert not _unsettled(graph)
    assert all(not _idle_stalls(state, fresh=True, queue_known=True) for state in graph)
    assert any(_edges(state) and _busy(state) for state in graph)
    unclosed = (Author(declared=True, approved=True), INITIAL[1])
    closed = (Author(declared=False, approved=True), INITIAL[1])
    assert unclosed in graph
    assert _edges(unclosed) == {0}
    assert _redundant(unclosed) == {0}
    assert closed in graph[unclosed]
    assert not _redundant(closed)
    for state in graph:
        for index in _redundant(state):
            author = state[index]
            assert author.declared and author.approved and author.request is Request.NONE


def test_lost_request_is_detected_as_soon_as_reviewer_is_idle() -> None:
    graph = _explore(lose=True, bypass=False)
    stuck = _unsettled(graph)
    assert stuck
    idle = {state for state in stuck if not _busy(state)}
    busy = stuck - idle
    assert idle and busy
    for state in idle:
        lost = frozenset(
            index for index, author in enumerate(state) if author.request is Request.LOST
        )
        assert lost
        assert _idle_stalls(state, fresh=True, queue_known=True) == lost
        assert not _idle_stalls(state, fresh=False, queue_known=True)
        assert not _idle_stalls(state, fresh=True, queue_known=False)
    assert all(not _idle_stalls(state, fresh=True, queue_known=True) for state in busy)


def test_inference_adds_missing_edges_and_deduplicates_declarations() -> None:
    graph = _explore(lose=False, bypass=False)
    for request in (Request.QUEUED, Request.ACTIVE):
        for declared in (True, False):
            state = (Author(request=request, declared=declared), INITIAL[1])
            assert state in graph
            assert _edges(state) == {0}
    assert not _edges(INITIAL)


def test_bypassing_readiness_opens_a_redundant_wait() -> None:
    graph = _explore(lose=False, bypass=True)
    redundant: State = (INITIAL[0], Author(request=Request.QUEUED, declared=True, approved=True))
    assert redundant in graph[INITIAL]
    assert _redundant(redundant) == {1}


def test_fallback_timeouts_include_the_boundary_and_exclude_human_waits() -> None:
    lost_idle: State = (Author(request=Request.LOST, declared=True), INITIAL[1])
    assert _findings(
        lost_idle, targets=("peer", "peer"), ages=(0, 0), fresh=True, queue_known=True
    ) == {(0, "I1")}
    assert (
        _findings(lost_idle, targets=("peer", "peer"), ages=(0, 0), fresh=True, queue_known=False)
        == frozenset()
    )
    assert (
        _findings(lost_idle, targets=("peer", "peer"), ages=(299, 0), fresh=True, queue_known=False)
        == frozenset()
    )
    assert _findings(
        lost_idle, targets=("peer", "peer"), ages=(300, 0), fresh=True, queue_known=False
    ) == {(0, "fallback")}
    assert _findings(
        lost_idle, targets=("peer", "peer"), ages=(300, 0), fresh=True, queue_known=True
    ) == {(0, "I1"), (0, "fallback")}
    assert (
        _findings(
            lost_idle, targets=("external", "peer"), ages=(899, 0), fresh=False, queue_known=False
        )
        == frozenset()
    )
    assert _findings(
        lost_idle, targets=("external", "peer"), ages=(900, 0), fresh=False, queue_known=False
    ) == {(0, "fallback")}
    assert (
        _findings(lost_idle, targets=("human", "peer"), ages=(901, 0), fresh=True, queue_known=True)
        == frozenset()
    )
    concurrent: State = (
        Author(request=Request.QUEUED, declared=True),
        Author(request=Request.QUEUED, declared=True),
    )
    assert _findings(
        concurrent, targets=("peer", "peer"), ages=(300, 0), fresh=True, queue_known=True
    ) == {(0, "fallback")}
