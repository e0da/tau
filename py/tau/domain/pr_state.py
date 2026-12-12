"""A pull request's state as one read model: its stack, the latest run of each check, and its
review. Pure: built from what the forge reports, shared by bookkeeping and the PR gate."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import cast

from tau.contracts.pr import PRRef

_OK = frozenset({"SUCCESS", "NEUTRAL"})
_RECORD_FOLDER_KINDS: Mapping[str, str] = {"teps": "tep", "adrs": "adr"}
_NON_RECORD_FOLDERS = frozenset(
    {"models", "principles", "retros", "specs", "standards", "workflows"}
)
_SCOPED_NUMBERED = re.compile(r"^(?P<kind>[a-z][a-z0-9]*)-(?P<num>\d+(?:\.\d+)?)(?:-.*)?$")
_SCOPED_PROVISIONAL = re.compile(r"^(?P<kind>[a-z][a-z0-9]*)-new-[a-z0-9][a-z0-9-]*$")
_BARE_NUMBERED = re.compile(r"^(?P<num>\d+(?:\.\d+)?)(?:-.*)?$")
_BARE_PROVISIONAL = re.compile(r"^new-[a-z0-9][a-z0-9-]*$")
_REVIEWER_LINE = re.compile(r"^Reviewer:\s*(\S+)", re.M)
_VERDICTS: Mapping[str, str] = {
    "APPROVED": "approved",
    "CHANGES_REQUESTED": "changes requested",
    "COMMENTED": "commented",
    "DISMISSED": "dismissed",
}


@dataclass(frozen=True, slots=True)
class Check:
    """The latest run of one check: `pass`, `fail`, `pending` or `skipped`."""

    name: str
    state: str
    link: str


@dataclass(frozen=True, slots=True)
class Record:
    """One TEP, ADR, or planning record changed by a pull request."""

    id: str
    path: str
    change: str
    provisional: bool = False


@dataclass(frozen=True, slots=True)
class AgentReview:
    """The review GitHub App's latest round, verdict, and reviewed head commit."""

    round: int
    verdict: str
    reviewer: str
    reviewed_head: str
    current_head: str
    head_moved: bool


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


def _scoped_record_id(stem: str) -> tuple[str, bool] | None:
    if m := _SCOPED_NUMBERED.fullmatch(stem):
        return f"{m['kind']}-{m['num']}", False
    if _SCOPED_PROVISIONAL.fullmatch(stem):
        return stem, True
    return None


def _bare_record_id(kind: str, stem: str) -> tuple[str, bool] | None:
    if m := _BARE_NUMBERED.fullmatch(stem):
        return f"{kind}-{m['num']}", False
    if _BARE_PROVISIONAL.fullmatch(stem):
        return f"{kind}-{stem}", True
    return None


def _parse_record(path: str, change: str) -> Record | None:
    match path.split("/"):
        case ["docs", folder, filename] if folder not in _NON_RECORD_FOLDERS and filename.endswith(
            ".md"
        ):
            stem = filename.removesuffix(".md")
            parsed = _scoped_record_id(stem)
            if parsed is None and (kind := _RECORD_FOLDER_KINDS.get(folder)):
                parsed = _bare_record_id(kind, stem)
            return Record(parsed[0], path, change, parsed[1]) if parsed else None
        case _:
            return None


DEFAULT_WIP_CAP = 4


@dataclass(frozen=True, slots=True)
class WipUnit:
    """One review unit: either a standalone PR or a stacked chain of open PRs."""

    prs: tuple[int, ...]
    waiting: bool


@dataclass(frozen=True, slots=True)
class WipStatus:
    """Open PR units for one repo judged against the configured WIP cap."""

    units: tuple[WipUnit, ...]
    cap: int

    @property
    def total(self) -> int:
        return len(self.units)

    @property
    def waiting(self) -> int:
        return sum(1 for u in self.units if u.waiting)

    @property
    def draft_only(self) -> int:
        return self.total - self.waiting

    @property
    def capped(self) -> bool:
        return self.waiting >= self.cap

    def message(self, action: str) -> str:
        return (
            f"WIP cap reached: {self.waiting}/{self.cap} PR unit(s) waiting on human review; "
            f"refusing {action}. Land or close open PRs first."
        )


def _stack_edges(
    prs: Sequence[PRRef],
) -> tuple[dict[int, int], dict[int, list[int]], dict[int, set[int]]]:
    by_head: dict[str, list[int]] = {}
    for p in prs:
        by_head.setdefault(p.head, []).append(p.number)
    parents: dict[int, int] = {}
    children: dict[int, list[int]] = {}
    neighbors: dict[int, set[int]] = {p.number: set() for p in prs}
    for p in prs:
        heads = by_head.get(p.base, [])
        if len(heads) == 1 and heads[0] != p.number:
            parent = heads[0]
            parents[p.number] = parent
            children.setdefault(parent, []).append(p.number)
            neighbors[parent].add(p.number)
            neighbors[p.number].add(parent)
    return parents, children, neighbors


def _component(start: int, neighbors: Mapping[int, set[int]]) -> set[int]:
    comp: set[int] = set()
    stack = [start]
    while stack:
        cur = stack.pop()
        if cur not in comp:
            comp.add(cur)
            stack.extend(neighbors[cur] - comp)
    return comp


def _order_component(
    members: set[int], children: Mapping[int, list[int]], parents: Mapping[int, int]
) -> tuple[int, ...]:
    ordered: list[int] = []
    visited: set[int] = set()
    queue = sorted(n for n in members if parents.get(n) not in members)
    while queue:
        node = queue.pop(0)
        visited.add(node)
        ordered.append(node)
        for child in sorted(children.get(node, ())):
            if child in members and child not in visited:
                queue.append(child)
    ordered.extend(sorted(members - visited))
    return tuple(ordered)


def wip_units(prs: Sequence[PRRef]) -> tuple[WipUnit, ...]:
    """Partition open PRs into connected review units so each stack (including forks) counts 1."""
    by_num = {p.number: p for p in prs}
    parents, children, neighbors = _stack_edges(prs)
    seen: set[int] = set()
    units: list[WipUnit] = []
    for num in sorted(by_num):
        if num in seen:
            continue
        comp = _component(num, neighbors)
        seen.update(comp)
        ordered = _order_component(comp, children, parents)
        units.append(WipUnit(ordered, any(not by_num[n].draft for n in ordered)))
    units.sort(key=lambda u: u.prs)
    return tuple(units)


def wip_status(prs: Sequence[PRRef], *, cap: int = DEFAULT_WIP_CAP) -> WipStatus:
    """Evaluate open PR units against `cap` (default 4)."""
    return WipStatus(wip_units(prs), cap)


def records(files: object) -> list[Record]:
    """TEPs, ADRs and planning records changed in `files`, provisional ids first."""
    items = cast(list[object], files) if isinstance(files, list) else []
    found: list[Record] = []
    for raw in (cast(dict[str, object], i) for i in items if isinstance(i, dict)):
        path = raw.get("path")
        if not isinstance(path, str):
            continue
        change = str(raw.get("changeType") or "changed").lower()
        if record := _parse_record(path, change):
            found.append(record)
    return sorted(found, key=lambda r: (not r.provisional, r.id, r.path))


def _review_login(raw: dict[str, object]) -> str:
    author = raw.get("author")
    return (
        str(cast(dict[str, object], author).get("login") or "") if isinstance(author, dict) else ""
    )


def _is_review_app(login: str) -> bool:
    return login.endswith(("[bot]", "-review"))


def agent_review(reviews: object, head_sha: object) -> AgentReview | None:
    """Latest review from the review GitHub App (bot login + `Reviewer:` line), or None."""
    items = cast(list[object], reviews) if isinstance(reviews, list) else []
    matched: list[tuple[str, str, dict[str, object]]] = []
    for raw in (cast(dict[str, object], i) for i in items if isinstance(i, dict)):
        if not _is_review_app(_review_login(raw)):
            continue
        body = str(raw.get("body") or "")
        if m := _REVIEWER_LINE.search(body):
            matched.append((str(raw.get("submittedAt") or ""), m.group(1), raw))
    if not matched:
        return None
    matched.sort(key=lambda entry: entry[0])
    _, reviewer, latest = matched[-1]
    state = str(latest.get("state") or "").upper()
    verdict = _VERDICTS.get(state, state.lower() or "commented")
    commit = latest.get("commit")
    reviewed_head = (
        str(cast(dict[str, object], commit).get("oid") or "") if isinstance(commit, dict) else ""
    )
    current_head = str(head_sha or "")
    moved = bool(current_head and reviewed_head and current_head != reviewed_head)
    return AgentReview(len(matched), verdict, reviewer, reviewed_head, current_head, moved)
