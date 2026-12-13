"""Repository metadata available through the forge."""

from dataclasses import dataclass
from typing import Literal, Protocol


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


@dataclass(frozen=True, slots=True)
class IssueSync:
    number: int
    url: str
    kind: str | None
    status: Literal["triage", "catalog_drift", "classified", "missing", "repaired"]
    labels: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class IssueSyncFailure:
    number: int
    error: str


@dataclass(frozen=True, slots=True)
class IssueSyncBatch:
    results: tuple[IssueSync, ...]
    failures: tuple[IssueSyncFailure, ...]


class Forge(Protocol):
    def list_issue_labels(self, repository: str) -> tuple[IssueLabel, ...]: ...
    def create_issue_label(self, repository: str, label: IssueLabel) -> None: ...
    def update_issue_label(self, repository: str, change: IssueLabelUpdate) -> None: ...
    def create_issue(self, repository: str, title: str, body: str, label: str) -> IssueSnapshot: ...
    def list_open_issues(self, repository: str) -> tuple[IssueSnapshot, ...]: ...
    def view_issue(self, repository: str, number: int) -> IssueSnapshot: ...
    def add_issue_label(self, repository: str, number: int, label: str) -> tuple[str, ...]: ...
