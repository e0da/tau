"""Pure rendering of a pull request's whole review state, unfiltered.

Refuses any paginated GraphQL connection rather than printing a partial answer.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import cast

from tau.contracts.pr import PRCheck, PRContextError

_PASSED_BUCKETS = frozenset({"pass", "skipping"})


def parse_repo(repo: str) -> tuple[str, str]:
    """Split and validate an `owner/repo` string."""
    owner, sep, name = repo.partition("/")
    if not sep or not owner or not name or "/" in name:
        raise ValueError(f"expected owner/repo, got {repo!r}")
    return owner, name


def unpassed_checks(checks: Sequence[PRCheck]) -> tuple[str, ...]:
    """Format every check whose bucket is neither `pass` nor `skipping`."""
    return tuple(
        f"- {check.bucket} {check.name} {check.link}"
        for check in checks
        if check.bucket not in _PASSED_BUCKETS
    )


def _mapping(value: object, what: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise PRContextError(f"pr-context: missing or malformed {what}")
    return cast(Mapping[str, object], value)


def _nodes(page: object, what: str) -> list[Mapping[str, object]]:
    page_map = _mapping(page, what)
    page_info = _mapping(page_map.get("pageInfo"), f"{what}.pageInfo")
    if page_info.get("hasNextPage"):
        raise PRContextError(f"pr-context: {what} has more than one page; nothing printed")
    raw_nodes = page_map.get("nodes")
    if not isinstance(raw_nodes, list):
        raise PRContextError(f"pr-context: missing nodes for {what}")
    return [_mapping(node, f"{what} item") for node in cast(list[object], raw_nodes)]


def _who(node: Mapping[str, object]) -> str:
    raw_author = node.get("author")
    login = (
        cast(Mapping[str, object], raw_author).get("login", "ghost")
        if isinstance(raw_author, Mapping)
        else "ghost"
    )
    return f"[{login} {node['createdAt']}]"


def render(data: Mapping[str, object], checks: Sequence[PRCheck] | None) -> str:
    """Format a GraphQL PR payload and its unpassed checks (None when not fetched)."""
    root = _mapping(data.get("data"), "data")
    repo = _mapping(root.get("repository"), "repository")
    pr = _mapping(repo.get("pullRequest"), "pullRequest")

    reviews = _nodes(pr.get("reviews"), "reviews")
    threads = _nodes(pr.get("reviewThreads"), "reviewThreads")
    comments = _nodes(pr.get("comments"), "comments")

    queue = ", in merge queue" if pr.get("isInMergeQueue") else ""
    out: list[str] = [
        f"# PR {pr['number']}: {pr['title']}",
        f"{pr['state']}{queue}, review decision {pr['reviewDecision']}",
        "",
        "## Body",
        str(pr.get("body") or "(empty)"),
        "",
        f"## Reviews ({len(reviews)})",
    ]
    for review in reviews:
        out += [
            f"{_who(review)} {review['state']}",
            str(review.get("body") or "(no body)"),
            "",
        ]
    unresolved = [thread for thread in threads if not thread.get("isResolved")]
    resolved = len(threads) - len(unresolved)
    out.append(
        f"## Unresolved threads ({len(unresolved)}; {resolved} resolved thread(s) not shown)"
    )
    for thread in unresolved:
        outdated = " (outdated)" if thread.get("isOutdated") else ""
        path = thread.get("path")
        out.append(f"### {path}:{thread.get('line')}{outdated}")
        for comment in _nodes(thread.get("comments"), f"thread on {path}"):
            out += [_who(comment), str(comment["body"]), ""]
    out.append(f"## Conversation comments ({len(comments)})")
    for comment in comments:
        out += [_who(comment), str(comment["body"]), ""]
    if checks is None:
        out.append("## Checks not fetched (--from-json)")
    else:
        unpassed = unpassed_checks(checks)
        out.append(f"## Checks not passed ({len(unpassed)})")
        out.extend(unpassed)
    return "\n".join(out) + "\n"
