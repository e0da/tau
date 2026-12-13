"""Repository metadata available through the forge."""

from dataclasses import dataclass
from typing import Protocol


class IssueLabelError(ValueError):
    """An issue label catalog could not be planned or reconciled."""


@dataclass(frozen=True, slots=True)
class IssueLabel:
    name: str
    color: str
    description: str


@dataclass(frozen=True, slots=True)
class IssueLabelUpdate:
    before: IssueLabel
    after: IssueLabel


@dataclass(frozen=True, slots=True)
class IssueLabelPlan:
    repository: str
    create: tuple[IssueLabel, ...]
    update: tuple[IssueLabelUpdate, ...]
    unchanged: tuple[IssueLabel, ...]
    unmanaged: tuple[IssueLabel, ...]


@dataclass(frozen=True, slots=True)
class IssueSnapshot:
    number: int
    url: str
    body: str
    labels: tuple[str, ...]


class Forge(Protocol):
    def list_issue_labels(self, repository: str) -> tuple[IssueLabel, ...]: ...
    def create_issue_label(self, repository: str, label: IssueLabel) -> None: ...
    def update_issue_label(self, repository: str, change: IssueLabelUpdate) -> None: ...
    def create_issue(self, repository: str, title: str, body: str, label: str) -> IssueSnapshot: ...
