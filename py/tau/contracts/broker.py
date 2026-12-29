"""Contract for the control-plane Git credential broker (#665)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class MintedGitCredential:
    username: str
    token: str = field(repr=False)
    expires_at: str


@dataclass(frozen=True)
class AutoMergeCheckResult:
    allowed: bool
    reason: str
    audit_id: str | None = None


class AutoMergeChecker(Protocol):
    """Port for checking auto-merge pointer eligibility with the control-plane broker."""

    def check_auto_merge(
        self,
        *,
        principal: str,
        repo: str,
        pr_number: int,
        base_branch: str,
        armed_prs: tuple[int, ...] = (),
    ) -> AutoMergeCheckResult: ...


class CredentialBrokerPort(Protocol):
    """Port for requesting short-lived single-repo Git credentials from the control plane."""

    def mint_git_credential(
        self, *, principal: str, repo: str, capability: str
    ) -> MintedGitCredential: ...
