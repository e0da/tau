"""Immutable contracts and errors for the pure Model 0028 Fleet CI Reactor (#788)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from tau.contracts.system_model import CiWorkerAvailability as CiWorkerAvailability

CiTrigger = Literal["push", "pull_request"]
CiPrAction = Literal["opened", "synchronize", "reopened", "ready_for_review", "converted_to_draft"]
ADMITTED_PR_ACTIONS: frozenset[str] = frozenset({"opened", "synchronize", "reopened"})
CiTestOutcome = Literal["success", "failure"]
CiVerdict = Literal["none", "success", "failure", "infra_error"]
CiOutboxStatus = Literal["none", "pending", "uncertain", "published"]
CiGateStatus = Literal["none", "pending", "success", "failure", "infra_error"]

_COMMIT_SHA_RE = re.compile(r"^[0-9a-f]{40}\Z")


class CiReactorError(Exception):
    """Raised when a guarded Fleet CI Reactor transition violates pool policy or state."""


class CiLeaseConflictError(CiReactorError):
    """Raised when a worker submits against an expired, superseded, or unowned lease (409)."""


@dataclass(frozen=True, slots=True)
class CiJobKey:
    """Canonical idempotency key for a private-repo CI check (`#CiJobKey`)."""

    repository_id: str
    commit_sha: str
    check_name: str

    def __post_init__(self) -> None:
        if not self.repository_id:
            raise ValueError("repository_id must be non-empty")
        if _COMMIT_SHA_RE.fullmatch(self.commit_sha) is None:
            raise ValueError("commit_sha must be a 40-character lowercase hex SHA")
        if not self.check_name:
            raise ValueError("check_name must be non-empty")


@dataclass(frozen=True, slots=True)
class CiReactorPolicy:
    """Server-clock failover, lease, retry, and gate policy for one job reactor."""

    priority_grace_ticks: int
    heartbeat_ttl_ticks: int
    lease_ttl_ticks: int
    max_infra_retries: int
    pending_rerequest_blocks: bool = True

    def __post_init__(self) -> None:
        for field_name in (
            "priority_grace_ticks",
            "heartbeat_ttl_ticks",
            "lease_ttl_ticks",
            "max_infra_retries",
        ):
            if getattr(self, field_name) < 1:
                raise ValueError(f"{field_name} must be >= 1")


@dataclass(frozen=True, slots=True)
class CiWorkerState:
    """Durable state for one worker node in the priority-tiered CI pool."""

    worker_id: str
    priority: int
    availability: CiWorkerAvailability = "active"
    last_heartbeat: int = 0
    active_lease_epoch: int = 0


@dataclass(frozen=True, slots=True)
class CiGenerationState:
    """Durable execution, lease, and outbox state for one `rerun_generation`."""

    gen_id: int
    queued_at: int
    external_id: str
    verdict: CiVerdict = "none"
    infra_retries: int = 0
    infra_exhausted: bool = False
    lease_owner: str = ""
    lease_epoch: int = 0
    lease_expires_at: int = 0
    outbox_status: CiOutboxStatus = "none"


@dataclass(frozen=True, slots=True)
class CiPrDeliveryDecision:
    """Pure admission-equivalence verdict for a pull_request lifecycle event (#842)."""

    admit_full_ci: bool
    run_ready_guards: bool
    reason: str
    verified_green: bool = False


@dataclass(frozen=True, slots=True)
class CiReactorState:
    """Complete pure state snapshot for one job key's Model 0028 reactor."""

    job_key: CiJobKey
    policy: CiReactorPolicy
    workers: tuple[CiWorkerState, ...]
    server_clock: int = 0
    push_delivered: bool = False
    pr_delivered: bool = False
    rerequest_count: int = 0
    current_gen: int = 0
    generations: tuple[CiGenerationState, ...] = ()
    next_lease_epoch: int = 1
    max_epoch_seen: int = 0
    gh_publish_order: tuple[int, ...] = ()
    gh_published_gen: int = 0
    gh_gate_status: CiGateStatus = "none"
    rerequest_pending_sent: bool = False
