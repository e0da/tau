"""A pull request's state as one read model: its stack, the latest run of each check, and its
review. Pure: built from what the forge reports, shared by bookkeeping and the PR gate."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import cast

from tau.contracts.pr import PRRef

_OK = frozenset({"SUCCESS", "NEUTRAL"})


@dataclass(frozen=True, slots=True)
class Check:
    """The latest run of one check: `pass`, `fail`, `pending` or `skipped`."""

    name: str
    state: str
    link: str


def stack_of(number: int, prs: Sequence[PRRef]) -> list[int]:
    """The PRs stacked with `number`, bottom first: each one's base is the head of the one below.
    Read from branches alone, so it needs no stack tool. A step is taken only when exactly one PR
    continues the chain, and no PR is visited twice, so a fork or a cycle ends the stack."""
    by_head: dict[str, list[PRRef]] = {}
    by_base: dict[str, list[PRRef]] = {}
    for p in prs:
        by_head.setdefault(p.head, []).append(p)
        by_base.setdefault(p.base, []).append(p)
    this = next((p for p in prs if p.number == number), None)
    if this is None:
        return [number]
    seen = {number}

    def walk(at: PRRef, step: dict[str, list[PRRef]], key: str) -> list[int]:
        found: list[int] = []
        while len(nxt := step.get(getattr(at, key), [])) == 1 and nxt[0].number not in seen:
            at = nxt[0]
            seen.add(at.number)
            found.append(at.number)
        return found

    below = walk(this, by_head, "base")
    return [*reversed(below), number, *walk(this, by_base, "head")]


def _key(check: dict[str, object]) -> tuple[str, str]:
    name = str(check.get("name") or check.get("context") or "unnamed check")
    return str(check.get("workflowName") or ""), name


def _recency(check: dict[str, object]) -> str:
    """Sort key for runs of one check; a run that hasn't started yet is the newest."""
    return str(check.get("startedAt") or check.get("createdAt") or "") or "~"


def latest_runs(rollup: object) -> list[dict[str, object]]:
    """The newest run of each check in a status rollup, so a superseded run never decides."""
    items = cast(list[object], rollup) if isinstance(rollup, list) else []
    latest: dict[tuple[str, str], dict[str, object]] = {}
    for check in (cast(dict[str, object], i) for i in items if isinstance(i, dict)):
        current = latest.get(_key(check))
        if current is None or _recency(check) >= _recency(current):
            latest[_key(check)] = check
    return list(latest.values())


def _state(check: dict[str, object]) -> str:
    if "state" in check and "status" not in check:
        state = str(check.get("state") or "").upper()
        return "pass" if state == "SUCCESS" else "pending" if state in ("", "PENDING") else "fail"
    if str(check.get("status") or "").upper() != "COMPLETED":
        return "pending"
    conclusion = str(check.get("conclusion") or "").upper()
    return "pass" if conclusion in _OK else "skipped" if conclusion == "SKIPPED" else "fail"


def checks(rollup: object) -> list[Check]:
    """The latest run of every check, sorted by name."""
    return sorted(
        (
            Check(_key(c)[1], _state(c), str(c.get("detailsUrl") or c.get("targetUrl") or ""))
            for c in latest_runs(rollup)
        ),
        key=lambda c: c.name,
    )
