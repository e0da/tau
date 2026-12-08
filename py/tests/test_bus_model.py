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
    """Prove at-most-once taking, with delivery reachable; the window alone double-delivers."""
    good = _reachable(Delivery(), _deliveries(seen_set=True))
    assert all(s.inbox <= 1 for s in good)
    assert any(s.inbox == 1 for s in good)  # and it is delivered
    # Seeded bug: trusting only the transport's dedupe window double-delivers after an outage.
    buggy = _reachable(Delivery(), _deliveries(seen_set=False))
    assert any(s.inbox > 1 for s in buggy)


# --- Invariant 2: tracked state never loses an update -------------------------------------
# Two writers each change a different field of one key. A write is a partial update: the
# writer's field, applied to the value it read. Modes:
#   "patch" - compare-and-set; a rejected writer re-reads and re-applies its patch (the design)
#   "whole" - compare-and-set, but the retry writes the whole value computed from the FIRST read
#   "blind" - no compare-and-set: last writer wins


@dataclass(frozen=True, slots=True)
class Store:
    revision: int = 0
    value: frozenset[str] = frozenset()  # the fields the stored value has set
    reads: tuple[tuple[str, int, frozenset[str]], ...] = ()  # (writer, revision, value) read
    first: tuple[tuple[str, frozenset[str]], ...] = ()  # whole value each writer computed first
    done: tuple[str, ...] = ()  # writers whose write landed


def _writes(mode: str) -> Callable[[Store], list[Store]]:
    def read_of(s: Store, who: str) -> tuple[int, frozenset[str]] | None:
        return next(((r, v) for w, r, v in s.reads if w == who), None)

    def first_of(s: Store, who: str) -> frozenset[str] | None:
        return next((v for w, v in s.first if w == who), None)

    def steps(s: Store) -> list[Store]:
        out: list[Store] = []
        for who in ("A", "B"):
            if who in s.done:
                continue
            seen = read_of(s, who)
            if seen is None:  # read the key
                first = s.first if first_of(s, who) else (*s.first, (who, s.value | {who}))
                out.append(replace(s, reads=(*s.reads, (who, s.revision, s.value)), first=first))
                continue
            revision, value = seen
            others = tuple(x for x in s.reads if x[0] != who)
            if mode != "blind" and revision != s.revision:  # rejected: re-read and retry
                out.append(replace(s, reads=others))
                continue
            new = first_of(s, who) if mode == "whole" else value | {who}
            assert new is not None
            out.append(
                replace(s, revision=s.revision + 1, value=new, reads=others, done=(*s.done, who))
            )
        return out

    return steps


def _lost(states: set[Store]) -> bool:
    return any(set(s.done) == {"A", "B"} and s.value != frozenset({"A", "B"}) for s in states)


def test_model_bus_state_never_loses_an_update() -> None:
    """Prove re-applied partial updates keep both fields; both seeded bugs lose one (SAT)."""
    good = _reachable(Store(), _writes("patch"))
    assert not _lost(good)
    assert any(set(s.done) == {"A", "B"} for s in good)  # both writes do land
    # Seeded bug 1: compare-and-set, but the retry rewrites the value computed from the first
    # read (tau.app.bus.set_state before partial updates).
    assert _lost(_reachable(Store(), _writes("whole")))
    # Seeded bug 2: no compare-and-set; the last writer wins.
    assert _lost(_reachable(Store(), _writes("blind")))


# --- Invariant 3: a subscription, once created, stays until deleted -----------------------
# Two subscribes for one member run at once (a harness hook and the agent). "list" stores the
# member's patterns as one list rewritten from a read (tau.app.bus.subscribe before this model);
# "each" makes every pattern its own durable consumer, created atomically.


@dataclass(frozen=True, slots=True)
class Subs:
    patterns: frozenset[str] = frozenset()  # what the transport holds
    reads: tuple[tuple[str, frozenset[str]], ...] = ()  # (subscriber, list it read)
    done: tuple[str, ...] = ()


def _subscribes(mode: str) -> Callable[[Subs], list[Subs]]:
    def steps(s: Subs) -> list[Subs]:
        out: list[Subs] = []
        for pattern in ("p", "q"):
            if pattern in s.done:
                continue
            if mode == "each":  # one atomic create per pattern
                out.append(replace(s, patterns=s.patterns | {pattern}, done=(*s.done, pattern)))
                continue
            read = next((v for w, v in s.reads if w == pattern), None)
            if read is None:
                out.append(replace(s, reads=(*s.reads, (pattern, s.patterns))))
            else:  # write back the list read, plus this pattern
                rest = tuple(x for x in s.reads if x[0] != pattern)
                new = read | {pattern}
                out.append(replace(s, patterns=new, reads=rest, done=(*s.done, pattern)))
        return out

    return steps


def test_model_bus_subscriptions_are_never_lost() -> None:
    """Prove per-pattern consumers keep both subscribes; a rewritten list loses one (SAT)."""
    done = frozenset({"p", "q"})
    good = _reachable(Subs(), _subscribes("each"))
    assert all(s.patterns == done for s in good if set(s.done) == done)
    assert any(set(s.done) == done for s in good)
    # Seeded bug: read the member's list, add one pattern, write the whole list back.
    buggy = _reachable(Subs(), _subscribes("list"))
    assert any(set(s.done) == done and s.patterns != done for s in buggy)
