"""Executable explicit-state model verification for model-0007-bus."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace

# Small scope: one message, two hosts' inboxes, up to three delivery attempts.
ATTEMPTS = 3


def _reachable[S](initial: S, steps: Callable[[S], Iterable[S]]) -> set[S]:
    seen, queue = {initial}, deque([initial])
    while queue:
        for nxt in steps(queue.popleft()):
            if nxt not in seen:
                seen.add(nxt)
                queue.append(nxt)
    return seen


# --- Invariant 1: exactly-once delivery under retries and outages -------------------------


@dataclass(frozen=True, slots=True)
class Delivery:
    attempts: int = 0  # deliveries the transport has made (retries included)
    inbox: int = 0  # copies of the message the subscriber has been handed
    seen: bool = False  # the subscriber's own record of message ids it has taken
    window_open: bool = True  # the transport's dedupe window still covers this id


def _deliveries(*, seen_set: bool) -> Callable[[Delivery], list[Delivery]]:
    def steps(s: Delivery) -> list[Delivery]:
        out: list[Delivery] = []
        if s.attempts < ATTEMPTS:  # a (re)delivery: an ack was lost, so the sender retries
            duplicate = s.attempts > 0 and s.window_open
            skip = duplicate or (seen_set and s.seen)
            taken = s.inbox if skip else s.inbox + 1
            out.append(replace(s, attempts=s.attempts + 1, inbox=taken, seen=s.seen or not skip))
        if s.window_open:  # a long outage outlives the transport's dedupe window
            out.append(replace(s, window_open=False))
        return out

    return steps


def test_model_bus_delivers_each_message_once() -> None:
    """Prove a subscriber takes each message at most once; the dedupe window alone fails (SAT)."""
    good = _reachable(Delivery(), _deliveries(seen_set=True))
    assert all(s.inbox <= 1 for s in good)
    assert any(s.inbox == 1 for s in good)  # and it is delivered
    # Seeded bug: trusting only the transport's dedupe window double-delivers after an outage.
    buggy = _reachable(Delivery(), _deliveries(seen_set=False))
    assert any(s.inbox > 1 for s in buggy)


# --- Invariant 2: tracked state never loses an update -------------------------------------


@dataclass(frozen=True, slots=True)
class Store:
    revision: int = 0
    value: tuple[str, ...] = ()  # the updates the stored value reflects
    a_read: int | None = None  # the revision writer A read before writing
    b_read: int | None = None
    lost: bool = False  # an update was overwritten without being reflected
    done: tuple[str, ...] = ()  # writers whose write was accepted


def _writes(*, compare_and_set: bool) -> Callable[[Store], list[Store]]:
    def write(s: Store, who: str, read: int | None) -> Store | None:
        if read is None or who in s.done:
            return None
        if compare_and_set and read != s.revision:
            return replace(s, **{f"{who.lower()}_read": None})  # rejected: re-read and retry
        base = s.value if read == s.revision else ()
        lost = s.lost or len(base) < len(s.value)
        done = (*s.done, who)
        return replace(s, revision=s.revision + 1, value=(*base, who), lost=lost, done=done)

    def steps(s: Store) -> list[Store]:
        out: list[Store] = []
        if s.a_read is None and "A" not in s.done:
            out.append(replace(s, a_read=s.revision))
        if s.b_read is None and "B" not in s.done:
            out.append(replace(s, b_read=s.revision))
        out.extend(w for w in (write(s, "A", s.a_read), write(s, "B", s.b_read)) if w)
        return out

    return steps


def test_model_bus_state_never_loses_an_update() -> None:
    """Prove compare-and-set keeps every update; a blind last-writer-wins loses one (SAT)."""
    good = _reachable(Store(), _writes(compare_and_set=True))
    assert not any(s.lost for s in good)
    assert any(set(s.value) == {"A", "B"} for s in good)
    # Seeded bug: two hosts writing blind from the same read; the second overwrites the first.
    buggy = _reachable(Store(), _writes(compare_and_set=False))
    assert any(s.lost for s in buggy)


# --- Invariant 3: trigger chains end -------------------------------------------------------

MAX_HOPS = 4
LOOP_BOUND = 2 * MAX_HOPS


def _hops(*, limit: bool) -> Callable[[int], list[int]]:
    """A trigger whose command publishes back to its own topic: each run adds one hop."""

    def steps(hops: int) -> list[int]:
        if limit and hops >= MAX_HOPS:
            return []  # refused: the envelope's hop count is spent
        return [hops + 1] if hops < LOOP_BOUND else []

    return steps


def test_model_bus_trigger_chains_end() -> None:
    """Prove a hop limit ends a self-triggering loop; without it the chain runs past any bound."""
    assert max(_reachable(0, _hops(limit=True))) == MAX_HOPS
    # Seeded bug: no hop limit; the loop reaches the exploration bound (it would run forever).
    assert max(_reachable(0, _hops(limit=False))) == LOOP_BOUND
