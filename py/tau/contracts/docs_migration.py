"""Contracts (ports) for docs migration GitHub issue storage."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class RepoMetadata:
    repo_id: str
    label_ids: dict[str, str]


@dataclass(frozen=True, slots=True)
class ExistingIssue:
    number: int
    node_id: str
    title: str
    body: str


@dataclass(frozen=True, slots=True)
class CreateIssueSpec:
    title: str
    body: str
    label_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class CreatedIssue:
    number: int
    node_id: str


@dataclass(frozen=True, slots=True)
class UpdateIssueSpec:
    node_id: str
    body: str


class DocsIssueStore(Protocol):
    """Batched GitHub issue store for docs migration."""

    def repo_metadata(self, repo: str) -> RepoMetadata: ...

    def list_existing_issues(self, repo: str) -> tuple[ExistingIssue, ...]: ...

    def create_issues_batch(
        self,
        repo_id: str,
        specs: Sequence[CreateIssueSpec],
    ) -> tuple[CreatedIssue, ...]: ...

    def update_issues_batch(self, updates: Sequence[UpdateIssueSpec]) -> None: ...
