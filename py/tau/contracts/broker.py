"""Contract for the control-plane Git credential broker (#665)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class MintedGitCredential:
    username: str
    token: str = field(repr=False)
    expires_at: str


class CredentialBrokerPort(Protocol):
    """Port for requesting short-lived single-repo Git credentials from the control plane."""

    def mint_git_credential(self, *, principal: str, repo: str) -> MintedGitCredential: ...
