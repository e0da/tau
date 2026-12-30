"""Contracts for the federated Model Room spine and Reflexion drift engine (#648, #649)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Protocol

ProcessWorkspace = Literal["py", "ex", "external"]
ProcessKind = Literal["invocation", "daemon", "service"]
StoreRole = Literal["owner", "mirror", "cache", "outbox"]
StoreScope = Literal["process", "machine", "fleet"]
IntentOwner = Literal["maintainer", "agent"]
AssumptionStatus = Literal["verified", "monitored", "unverified"]
AuthorityProfile = Literal["three_principal", "advisory"]
PrincipalKind = Literal["human_sovereign", "github_app"]
ReviewGroupMemberKind = Literal["human_sovereign", "github_app", "any"]
MergeMethod = Literal["merge", "squash", "rebase"]
StackedMergeMethod = Literal["merge", "rebase"]
RolloutChannel = Literal["stable", "prerelease"]
RolloutStageKind = Literal["control_plane", "fleet_host", "overlay_pin"]
RolloutArtifactKind = Literal["container_image", "cli_bundle", "overlay_pin_pr"]
CiWorkerAvailability = Literal["active", "draining", "paused"]
CiWorkerPauseReason = Literal["manual", "battery_low", "cpu_high", "maintenance"]
CiRepoVisibility = Literal["private"]
CapabilityName = Literal[
    "open_pr",
    "push_branch",
    "approve_pr",
    "post_pr_review",
    "post_review_check",
    "post_ci_check",
    "arm_auto_merge",
    "cut_release_tag",
    "bypass_protect_main",
    "read_repo",
]
PropertyClass = Literal[
    "structural",
    "algebraic",
    "safety",
    "liveness",
    "statistical",
    "hyperproperty",
]
EvidenceLevel = Literal[
    "types",
    "db_constraint",
    "pbt",
    "mutation",
    "simulated",
    "model_checked",
    "bounded_symbolic",
    "inductive",
    "lean_proved",
    "runtime_monitor",
]
FactKind = Literal[
    "local_store_write",
    "otp_module_defined",
    "otp_child_supervised",
    "bound_path_exists",
]
DriftKind = Literal["convergence", "divergence", "absence"]
TransitionalAdapterReasonKind = Literal["migration_in_flight"]


@dataclass(frozen=True)
class ProcessSpec:
    id: str
    workspace: ProcessWorkspace
    kind: ProcessKind
    bound_to: tuple[str, ...]
    supervised_children: tuple[str, ...] = ()


@dataclass(frozen=True)
class BackingServiceSpec:
    id: str
    kind: str
    description: str


@dataclass(frozen=True)
class StoreSpec:
    id: str
    role: StoreRole
    scope: StoreScope
    hosted_by: str
    owner_process: str
    bound_to: tuple[str, ...]
    intent_owner: IntentOwner


@dataclass(frozen=True)
class TransitionalStoreAdapterSpec:
    id: str
    path: str
    reason_kind: TransitionalAdapterReasonKind
    tracking_issue: str
    sunset_trigger: str
    store: str | None = None


@dataclass(frozen=True)
class SurfaceSpec:
    id: str
    kind: str
    bound_to: tuple[str, ...]


@dataclass(frozen=True)
class AssumptionSpec:
    id: str
    statement: str
    status: AssumptionStatus
    owner: IntentOwner
    monitored_by: str | None = None


@dataclass(frozen=True)
class BehaviorSpec:
    id: str
    summary: str
    implemented_by: tuple[str, ...]
    surfaces: tuple[str, ...] = ()
    inputs: tuple[str, ...] = ()
    outputs: tuple[str, ...] = ()
    multi_impl_rationale: str | None = None
    conformance_suite: str | None = None
    claims: tuple[str, ...] = ()


@dataclass(frozen=True)
class ClaimSpec:
    id: str
    goal: str
    property_class: PropertyClass
    subjects: tuple[str, ...]
    required_evidence: EvidenceLevel
    observed_evidence: EvidenceLevel
    conformance_bridge: str
    assumptions: tuple[str, ...]
    open_defeaters: tuple[str, ...]


@dataclass(frozen=True)
class TrustBoundarySpec:
    id: str
    description: str
    allowed_harnesses: tuple[str, ...]
    authority_profile: AuthorityProfile


@dataclass(frozen=True)
class PrincipalSpec:
    id: str
    kind: PrincipalKind
    trust_boundary: str
    capabilities: tuple[CapabilityName, ...]
    description: str


@dataclass(frozen=True)
class RepoAuthorityBindingSpec:
    id: str
    trust_boundary: str
    authority_profile: AuthorityProfile
    approver_principal: str | None = None
    author_principal: str | None = None
    review_principal: str | None = None


@dataclass(frozen=True)
class ReviewGroupSpec:
    id: str
    description: str
    trust_boundary: str
    member_kind: ReviewGroupMemberKind
    members: tuple[str, ...]


@dataclass(frozen=True)
class QuorumRequirementSpec:
    group: str
    min_approvals: int
    exclude_author: bool = True
    allow_overlap: bool = False
    path_globs: tuple[str, ...] = ()


@dataclass(frozen=True)
class DraftToReadyPolicySpec:
    quorums: tuple[QuorumRequirementSpec, ...]
    require_ci_green: bool = True
    require_zero_unresolved_threads: bool = True
    require_zero_changes_requested: bool = True
    require_zero_unresolved_decisions: bool = True


@dataclass(frozen=True)
class ReadyToMergePolicySpec:
    require_draft_to_ready: bool
    quorums: tuple[QuorumRequirementSpec, ...]
    stacked_merge_method: StackedMergeMethod
    standalone_merge_method: MergeMethod


@dataclass(frozen=True)
class ReviewPolicySpec:
    id: str
    description: str
    trust_boundary: str
    draft_to_ready: DraftToReadyPolicySpec
    ready_to_merge: ReadyToMergePolicySpec


@dataclass(frozen=True)
class RolloutTargetSpec:
    id: str
    description: str
    kind: RolloutStageKind
    stage: int
    channel: RolloutChannel
    artifact_kind: RolloutArtifactKind
    trust_boundary: str
    health_probe: str
    require_attestation: bool = True


@dataclass(frozen=True)
class RolloutPolicySpec:
    id: str
    description: str
    trust_boundary: str
    targets: dict[str, RolloutTargetSpec] = field(default_factory=dict)
    require_monotonic_semver: bool = True
    auto_rollback_on_failure: bool = True
    quarantine_failed_release: bool = True
    require_prior_stage_healthy: bool = True


@dataclass(frozen=True)
class CiWorkerPausePolicySpec:
    allowed_reasons: tuple[CiWorkerPauseReason, ...]
    drain_active_lease: bool
    manual_allowed: bool = True
    auto_pause_triggers: tuple[str, ...] = ()


@dataclass(frozen=True)
class CiWorkerNodeSpec:
    id: str
    description: str
    priority: int
    trust_boundary: str
    availability: CiWorkerAvailability
    capabilities: tuple[str, ...]
    pause_policy: CiWorkerPausePolicySpec | None = None
    pause_reason: CiWorkerPauseReason | None = None


@dataclass(frozen=True)
class CiWorkerPoolSpec:
    id: str
    description: str
    trust_boundary: str
    ci_principal: str
    repo_visibility: CiRepoVisibility
    failover_grace_seconds: int
    heartbeat_stale_seconds: int
    max_infra_retries: int
    workers: dict[str, CiWorkerNodeSpec]
    reject_fork_prs: bool
    pending_rerequest_blocks: bool = True


@dataclass(frozen=True)
class SystemModel:
    processes: dict[str, ProcessSpec] = field(default_factory=dict)
    backing_services: dict[str, BackingServiceSpec] = field(default_factory=dict)
    stores: dict[str, StoreSpec] = field(default_factory=dict)
    transitional_store_adapters: dict[str, TransitionalStoreAdapterSpec] = field(
        default_factory=dict
    )
    surfaces: dict[str, SurfaceSpec] = field(default_factory=dict)
    assumptions: dict[str, AssumptionSpec] = field(default_factory=dict)
    behaviors: dict[str, BehaviorSpec] = field(default_factory=dict)
    claims: dict[str, ClaimSpec] = field(default_factory=dict)
    trust_boundaries: dict[str, TrustBoundarySpec] = field(default_factory=dict)
    principals: dict[str, PrincipalSpec] = field(default_factory=dict)
    repo_authority_bindings: dict[str, RepoAuthorityBindingSpec] = field(default_factory=dict)
    review_groups: dict[str, ReviewGroupSpec] = field(default_factory=dict)
    review_policies: dict[str, ReviewPolicySpec] = field(default_factory=dict)
    rollout_policies: dict[str, RolloutPolicySpec] = field(default_factory=dict)
    ci_worker_pools: dict[str, CiWorkerPoolSpec] = field(default_factory=dict)


@dataclass(frozen=True)
class ExtractedFact:
    kind: FactKind
    subject_id: str
    source_path: str
    detail: str


@dataclass(frozen=True)
class DriftFinding:
    kind: DriftKind
    category: str
    subject_id: str
    source_path: str
    message: str


@dataclass(frozen=True)
class ClaimAudit:
    claim_id: str
    goal: str
    property_class: PropertyClass
    required_evidence: EvidenceLevel
    observed_evidence: EvidenceLevel
    evidence_gap: bool
    open_defeaters: tuple[str, ...]
    unverified_assumptions: tuple[str, ...]


@dataclass(frozen=True)
class DriftReport:
    convergences: tuple[DriftFinding, ...]
    divergences: tuple[DriftFinding, ...]
    absences: tuple[DriftFinding, ...]
    claim_audits: tuple[ClaimAudit, ...]

    @property
    def drift_count(self) -> int:
        return len(self.divergences) + len(self.absences)

    @property
    def open_defeater_count(self) -> int:
        return sum(len(c.open_defeaters) for c in self.claim_audits)


@dataclass(frozen=True)
class TraceReport:
    target: str
    behaviors: tuple[str, ...]
    processes: tuple[str, ...]
    stores: tuple[str, ...]
    surfaces: tuple[str, ...]
    claims: tuple[str, ...]
    blind_spots: tuple[str, ...]


ReflexionDriftReport = DriftReport


class SystemModelNotFoundError(RuntimeError):
    """Raised when a repository checkout does not declare ``schemas/system_model.cue``."""

    def __init__(self, search_start: Path) -> None:
        self.search_start = search_start
        super().__init__(f"no schemas/system_model.cue found at or above {search_start}")


class SystemModelPort(Protocol):
    """Port for loading the federated system model and extracting repository facts."""

    def load_model(self, repo_root: Path | None = None) -> SystemModel: ...

    def extract_facts(
        self,
        model: SystemModel,
        repo_root: Path | None = None,
    ) -> tuple[ExtractedFact, ...]: ...
