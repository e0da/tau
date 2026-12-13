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


def has_kind_header(body: str) -> bool:
    return body.startswith(_PREFIX)


def declared_kind(body: str) -> str | None:
    lines = body.splitlines()
    if not lines or (len(lines) > 1 and lines[1]):
        return None
    header = lines[0]
    if not header.startswith(_PREFIX) or not header.endswith(_SUFFIX):
        return None
    kind = header[len(_PREFIX) : -len(_SUFFIX)]
    return kind if kind in ISSUE_KINDS else None


def filing_body(kind: str, body: str) -> str:
    if kind not in ISSUE_KINDS:
        raise IssueLabelError(f"Unknown issue kind: {kind!r}.")
    if has_kind_header(body):
        raise IssueLabelError("The body already contains a reserved issue-kind marker.")
    return f"{_PREFIX}{kind}{_SUFFIX}\n\n{body}"
