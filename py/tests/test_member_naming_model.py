"""Executable explicit-state model verification for model-0010-member-naming."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, replace

# Small scope: two panes, two candidate names, the bus may go down and come back once,
# and one surface write may fail.
NAMES = ("n1", "n2")
OUTAGES = 1
WRITE_FAULTS = 1


@dataclass(frozen=True, slots=True)
class Protocol:
    """The naming protocol's choices; each seeded defect flips exactly one."""

    surfaces_when_bus_down: bool = True  # title, block label and color set even with no bus
    refuse_clash: bool = True  # the bus refuses a label another member holds
    recheck_on_reconnect: bool = True  # an unchecked name is checked once the bus is back
    check_repairs: bool = True  # member check rewrites a surface that disagrees


@dataclass(frozen=True, slots=True)
class Pane:
    name: str | None = None  # the name this pane was given
    title: str | None = None  # the harness title the terminal shows
    label: str | None = None  # the Rex block label
    checked: bool = False  # the bus confirmed the name unique (holds the label)


@dataclass(frozen=True, slots=True)
class State:
    panes: tuple[Pane, Pane] = (Pane(), Pane())
    bus_up: bool = True
    held: tuple[tuple[str, int], ...] = ()  # (label, pane) pairs the bus holds
    outages: int = OUTAGES
    write_faults: int = WRITE_FAULTS


def _with(s: State, i: int, pane: Pane) -> State:
    panes = (pane, s.panes[1]) if i == 0 else (s.panes[0], pane)
    return replace(s, panes=panes)


def _holder(s: State, label: str) -> int | None:
    return next((p for held, p in s.held if held == label), None)


def _claim(p: Protocol, s: State, i: int, name: str) -> State:
    """The bus side of join: hold the label, or refuse a clash by taking the other name."""
    holder = _holder(s, name)
    if holder is not None and holder != i and p.refuse_clash:
        other = next(n for n in NAMES if n != name)
        renamed = Pane(name=other, title=other, label=other)
        return _claim(p, _with(s, i, renamed), i, other) if _holder(s, other) is None else s
    held = (*((label, q) for label, q in s.held if q != i), (name, i))
    return replace(_with(s, i, replace(s.panes[i], checked=True)), held=held)


def _joins(p: Protocol, s: State, i: int) -> list[State]:
    """Join: name the surfaces, then claim on the bus if it's up; or tear the label write."""
    out: list[State] = []
    for name in NAMES:
        named = Pane(name=name)
        if s.bus_up or p.surfaces_when_bus_down:
            named = replace(named, title=name, label=name)
        joined = _with(s, i, named)
        out.append(_claim(p, joined, i, name) if s.bus_up else joined)
        if s.write_faults > 0:
            torn = _with(s, i, Pane(name=name, title=name))
            out.append(replace(torn, write_faults=s.write_faults - 1))
    return out


def _steps(p: Protocol, s: State) -> list[State]:
    out: list[State] = []
    for i, pane in enumerate(s.panes):
        if pane.name is None:
            out.extend(_joins(p, s, i))
        elif s.bus_up and not pane.checked and p.recheck_on_reconnect:
            out.append(_claim(p, s, i, pane.name))
        if pane.name is not None and p.check_repairs and pane.label != pane.name:
            out.append(_with(s, i, replace(pane, title=pane.name, label=pane.name)))
    if s.bus_up and s.outages > 0:
        out.append(replace(s, bus_up=False, outages=s.outages - 1))
    if not s.bus_up:
        out.append(replace(s, bus_up=True))
    return out


def explore(p: Protocol) -> tuple[set[State], dict[State, list[State]]]:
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


def _settled(s: State) -> bool:
    names = [pane.name for pane in s.panes]
    return (
        all(pane.name is not None and pane.checked for pane in s.panes)
        and len(set(names)) == len(names)
        and all(pane.title == pane.name == pane.label for pane in s.panes)
    )


def stuck(p: Protocol) -> set[State]:
    """Reachable states from which no state with unique, checked, agreeing names is reachable."""
    seen, edges = explore(p)
    can_settle = {s for s in seen if _settled(s)}
    changed = True
    while changed:
        grown = {s for s in seen - can_settle if any(t in can_settle for t in edges[s])}
        can_settle |= grown
        changed = bool(grown)
    return seen - can_settle


def _down_join_leaves_unnamed(p: Protocol) -> bool:
    """A pane that joined while the bus was down shows no name on its surfaces."""
    seen, _ = explore(p)
    return any(
        not s.bus_up and pane.name is not None and pane.title is None
        for s in seen
        for pane in s.panes
    )


def test_model_surfaces_agree_with_the_bus_down() -> None:
    """Prove a join names its surfaces with the bus down; naming only via the bus doesn't."""
    assert not _down_join_leaves_unnamed(Protocol())
    assert _down_join_leaves_unnamed(Protocol(surfaces_when_bus_down=False))


def test_model_two_checked_members_never_share_a_label() -> None:
    """Prove no two checked panes hold one name; without clash refusal they do (seeded)."""

    def shared(p: Protocol) -> bool:
        seen, _ = explore(p)
        return any(
            all(pane.checked for pane in s.panes) and s.panes[0].name == s.panes[1].name
            for s in seen
        )

    assert not shared(Protocol())
    assert shared(Protocol(refuse_clash=False))


def test_model_names_settle_unique_and_agreeing() -> None:
    """Prove every run can still end unique, checked and agreeing; each seeded defect sticks."""
    assert not stuck(Protocol())
    # Seeded defect: a name given while the bus was down is never checked for a clash.
    assert stuck(Protocol(recheck_on_reconnect=False))
    # Seeded defect: a torn write (title set, label not) is never repaired.
    assert stuck(Protocol(check_repairs=False))
