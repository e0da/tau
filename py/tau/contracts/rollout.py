"""Immutable data shapes and port protocols for staged fleet release rollout (#780)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from tau.contracts.system_model import RolloutTargetSpec


class RolloutError(Exception):
    """Raised when rollout state, release fetch, or target execution fails closed."""


@dataclass(frozen=True)
class ReleaseArtifact:
    """Immutable push-published release artifact candidate."""

    version: str
    semver: tuple[int, int, int]
    prerelease: bool
    attested: bool
    digest: str


@dataclass(frozen=True)
class TargetRolloutState:
    """Observed rollout state for a single fleet target."""

    target_id: str
    current_release: str
    last_known_good: str
    healthy: bool
    quarantined_releases: frozenset[str] = frozenset()


@dataclass(frozen=True)
class ExecutionOutcome:
    """Observed result of applying a release and running the target health probe."""

    applied: bool
    probe_passed: bool
    detail: str
    rollback_succeeded: bool | None = None


class RolloutStore(Protocol):
    """Central persistence port for fleet rollout target state (store.rollout_state)."""

    def load_states(self, policy_id: str) -> dict[str, TargetRolloutState]: ...

    def save_state(self, policy_id: str, state: TargetRolloutState) -> None: ...


class RolloutExecutor(Protocol):
    """Target execution and post-switch health-probe port."""

    def apply_target(
        self,
        target: RolloutTargetSpec,
        release: ReleaseArtifact,
        *,
        previous_good: str,
    ) -> ExecutionOutcome: ...


class ReleaseSource(Protocol):
    """Upstream release metadata and attestation lookup port."""

    def fetch_release(
        self,
        repo: str,
        version: str | None = None,
        *,
        include_prerelease: bool = False,
    ) -> ReleaseArtifact: ...
