"""Repository metadata available through the forge."""

from dataclasses import dataclass
from typing import Protocol


class IssueLabelError(ValueError):
    """An issue label catalog could not be read or interpreted."""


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


class Forge(Protocol):
    def list_issue_labels(self, repository: str) -> tuple[IssueLabel, ...]: ...
