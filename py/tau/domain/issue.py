"""The issue's declared kind and searchable GitHub label."""

from tau.contracts.forge import IssueLabelError

ISSUE_KINDS = frozenset(
    {
        "adr",
        "bug",
        "concern",
        "documentation",
        "enhancement",
        "initiative",
        "miss",
        "project",
        "retro-proposal",
        "tep",
    }
)
_PREFIX = "<!-- tau:issue-kind="
_SUFFIX = " -->"


def _markers(body: str) -> tuple[str, ...]:
    return tuple(line for line in body.splitlines() if line.startswith(_PREFIX))


def declared_kind(body: str) -> str | None:
    markers = _markers(body)
    if len(markers) == 1 and markers[0].endswith(_SUFFIX):
        kind = markers[0][len(_PREFIX) : -len(_SUFFIX)]
        if kind in ISSUE_KINDS:
            return kind
    return None


def filing_body(kind: str, body: str) -> str:
    if kind not in ISSUE_KINDS:
        raise IssueLabelError(f"Unknown issue kind: {kind!r}.")
    if _markers(body):
        raise IssueLabelError("The body already contains a reserved issue-kind marker.")
    return f"{_PREFIX}{kind}{_SUFFIX}\n\n{body}"
