"""File issues with a declared kind and reconcile their projected label."""

from dataclasses import replace

from tau.contracts.forge import Forge, IssueLabelError, IssueSnapshot, IssueSync
from tau.domain.issue import ISSUE_KINDS, declared_kind, filing_body


def _provisioned(repository: str, kind: str, forge: Forge) -> bool:
    return any(label.name == kind for label in forge.list_issue_labels(repository))


def create(repository: str, kind: str, title: str, body: str, *, forge: Forge) -> IssueSnapshot:
    marked = filing_body(kind, body)
    if not _provisioned(repository, kind, forge):
        raise IssueLabelError(
            f"The label catalog for {repository} lacks {kind!r}; run catalog plan/apply."
        )
    result = forge.create_issue(repository, title, marked, kind)
    if kind not in result.labels:
        raise IssueLabelError(
            f"Issue created at {result.url} without {kind!r}; run issue sync with write access."
        )
    return result


def sync(repository: str, number: int, *, check: bool = False, forge: Forge) -> IssueSync:
    issue = forge.view_issue(repository, number)
    kind = declared_kind(issue.body)
    result = IssueSync(issue.number, issue.url, kind, "triage", issue.labels)
    existing = {label.casefold() for label in issue.labels}
    if kind is None or (existing & ISSUE_KINDS) - {kind}:
        return result
    if not _provisioned(repository, kind, forge):
        return replace(result, status="catalog_drift")
    if kind in existing or check:
        return replace(result, status="classified" if kind in existing else "missing")
    labels = forge.add_issue_label(repository, number, kind)
    if kind not in labels:
        raise IssueLabelError(f"GitHub did not add {kind!r} to {issue.url}.")
    return replace(result, status="repaired", labels=labels)
