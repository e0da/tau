"""Outbound port and payload types for GitHub PR operations (ADR-0003)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol


@dataclass(frozen=True, slots=True)
class PullRequest:
    """Typed pull request snapshot returned by `Forge.view_pr` and `Pulls.view_pr`."""

    author_login: str = ""
    base_ref_name: str = ""
    base_ref_oid: str = ""
    head_ref_name: str = ""
    head_ref_oid: str = ""
    is_draft: bool = False
    merge_state_status: str = ""
    mergeable: str = "MERGEABLE"
    review_decision: str = ""
    state: str = "OPEN"
    unresolved_threads: int | None = 0
    commit_count: int | None = 0
    reviews: tuple[dict[str, object], ...] = ()
    files: tuple[dict[str, object], ...] = ()
    status_check_rollup: tuple[dict[str, object], ...] = ()
    body: str = ""
    auto_merge_enabled: bool = False
    title: str = ""
    changed_file_count: int | None = None


@dataclass(frozen=True, slots=True)
class PRRef:
    """An open pull request's number, branches it joins, and draft state."""

    number: int
    base: str
    head: str
    draft: bool = False
    auto_merge_enabled: bool = False


class WipCapError(Exception):
    """Refused because open PR units waiting on human review reached the configured WIP cap."""


class DraftRequiredError(Exception):
    """Refused because pull requests must be opened as drafts until CI and review pass (#594)."""


@dataclass(frozen=True, slots=True)
class Comment:
    """One conversation comment on a pull request."""

    id: int
    body: str


Dismissal = Literal["none", "push", "hand"]
"""How GitHub dismissed a review: not at all, for a push, or by a person."""


@dataclass(frozen=True)
class Review:
    """One review as submitted; `state` stays the submitted verdict after GitHub dismisses it."""

    id: int
    url: str
    login: str
    state: str
    commit: str
    submitted_at: str
    dismissal: Dismissal


class Forge(Protocol):
    """Port for the GitHub CLI calls the PR ready and merge actions make."""

    def view_pr(self, pr_number: int) -> PullRequest: ...
    def stack_prs(self, pr_number: int) -> list[int]: ...
    def reviews(self, pr_number: int) -> list[Review]: ...
    def approve(self, pr_number: int, *, head_sha: str, body: str) -> int: ...
    def mark_ready(self, pr_number: int) -> int: ...
    def merge_pr(self, pr_number: int, *, head_sha: str) -> int: ...


@dataclass(frozen=True, slots=True)
class NewPR:
    """Fields for opening a pull request through tau."""

    title: str
    body: str = ""
    base: str = ""
    draft: bool = True


class PRCreator(Protocol):
    """Port for opening a pull request on the forge."""

    def create_pr(
        self, *, title: str, body: str = "", base: str = "", draft: bool = False
    ) -> int: ...


class Thread(Protocol):
    """Port for a pull request's conversation comments."""

    def comments(self, pr_number: int) -> list[Comment]: ...
    def add_comment(self, pr_number: int, body: str) -> None: ...
    def edit_comment(self, comment_id: int, body: str) -> None: ...


class PRContextError(RuntimeError):
    """A PR context read refused a truncated, empty, or malformed forge answer."""


@dataclass(frozen=True, slots=True)
class PRCheck:
    """One pull request check bucket reported by the forge."""

    name: str
    bucket: str
    link: str


@dataclass(frozen=True, slots=True)
class RequiredCheck:
    """One required status check from branch rulesets or classic branch protection."""

    context: str
    integration_id: int | None = None


class Pulls(Protocol):
    """Port for the repository's open pull requests and each one's state."""

    def open_prs(self) -> list[PRRef]: ...
    def view_pr(self, pr_number: int) -> PullRequest: ...


class ReviewContext(Protocol):
    """Port for fetching a pull request's whole review context and check buckets."""

    def pr_context_graphql(self, repo: str, pr_number: int) -> dict[str, object]: ...
    def pr_checks(self, repo: str, pr_number: int) -> list[PRCheck]: ...


class StackMembership(Protocol):
    """Port for checking whether a pull request belongs to a real GitHub Stack (#690)."""

    def pr_stack_id(self, pr_number: int, *, repo: str | None = None) -> str | None: ...


class PrBodyReader(Protocol):
    """Narrow read-only port for PR body and changed paths (requires only `pull-requests: read`)."""

    def view_pr_body_and_files(self, pr_number: int) -> tuple[str, tuple[str, ...]]: ...
