"""Data shapes for agent lanes, observations, drift, and reconciliation plans (TEP-0346)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class LaneState(StrEnum):
    """Lifecycle state of a lane."""

    PROVISIONED = "provisioned"
    ACTIVE = "active"
    WAITING = "waiting"
    IDLE = "idle"
    RETIRED = "retired"


class WaitReason(StrEnum):
    """Named blocker when a lane is in the WAITING state."""

    REVIEW = "review"
    MERGE = "merge"
    HUMAN = "human"
    CI = "ci"


class ResourceKind(StrEnum):
    """Built-in resource kinds a lane may own. Overlays may add custom string kinds."""

    PANE = "pane"
    CLONE = "clone"
    WORKTREE = "worktree"
    BRANCH = "branch"
    PR = "pr"


class DriftKind(StrEnum):
    """Categories of drift between desired/recorded lanes and observed reality."""

    ORPHANED_RESOURCE = "orphaned_resource"
    WRONG_PLACE = "wrong_place"
    STUCK_HARNESS = "stuck_harness"
    FINISHED_BUT_HELD = "finished_but_held"
    IDLE_LANE = "idle_lane"
    OVER_CAP = "over_cap"
    OWNERSHIP_CONFLICT = "ownership_conflict"


class ActionKind(StrEnum):
    """Planned actions emitted by reconciliation, tidy, or retire (REQ-2 dry-run plans)."""

    DELETE_BRANCH = "delete_branch"
    REMOVE_WORKTREE = "remove_worktree"
    CLOSE_PANE = "close_pane"
    RELEASE_RESOURCE = "release_resource"
    WRITE_HANDOFF = "write_handoff"
    RETIRE_LANE = "retire_lane"


@dataclass(frozen=True, slots=True)
class ResourceRef:
    """Explicitly recorded ownership reference to a lane resource (D3)."""

    kind: str
    id: str
    host: str | None = None
    path_or_uri: str | None = None


@dataclass(frozen=True, slots=True)
class Handoff:
    """Handoff record persisted in Bus KV on lane.<lane-id> before resource release (REQ-5)."""

    lane_id: str
    summary: str
    hand_off_to: str | None = None
    open_prs: tuple[str, ...] = ()
    unpushed_branches: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class LaneSpec:
    """Desired configuration for a lane."""

    lane_id: str
    task: str
    repo: str
    harness: str
    host: str


@dataclass(frozen=True, slots=True)
class LaneRecord:
    """Persisted record of a lane in Bus KV (lane.<lane-id>)."""

    lane_id: str
    task: str
    repo: str
    harness: str
    host: str
    state: LaneState
    resources: tuple[ResourceRef, ...] = ()
    waiting_on: WaitReason | None = None
    handoff: Handoff | None = None


@dataclass(frozen=True, slots=True)
class ObservedPane:
    """Snapshot of a terminal pane and its classified harness screen."""

    pane_id: str
    host: str
    cwd: str | None = None
    label: str | None = None
    command: str | None = None
    screen_status: str = "unknown"
    stuck_kind: str | None = None
    screen_snippet: str | None = None


@dataclass(frozen=True, slots=True)
class ObservedWorktree:
    """Snapshot of a git worktree on a host."""

    path: str
    repo: str
    branch: str | None
    host: str
    clean: bool = True
    unpushed_count: int = 0


@dataclass(frozen=True, slots=True)
class ObservedBranch:
    """Snapshot of a local git branch on a host."""

    repo: str
    branch: str
    host: str
    unpushed_count: int = 0
    clean: bool = True

    @property
    def ref_id(self) -> str:
        return f"{self.repo}:{self.branch}"


@dataclass(frozen=True, slots=True)
class ObservedPR:
    """Snapshot of a pull request from the forge."""

    repo: str
    number: int
    branch: str
    state: str
    awaiting_human_review: bool = False

    @property
    def ref_id(self) -> str:
        return f"{self.repo}#{self.number}"


@dataclass(frozen=True, slots=True)
class ObservedClone:
    """Snapshot of a git clone on a host."""

    path: str
    repo: str
    host: str


@dataclass(frozen=True, slots=True)
class ObservedWorld:
    """Complete read-only observation snapshot across hosts, git, forge, and overlays."""

    panes: tuple[ObservedPane, ...] = ()
    clones: tuple[ObservedClone, ...] = ()
    worktrees: tuple[ObservedWorktree, ...] = ()
    branches: tuple[ObservedBranch, ...] = ()
    prs: tuple[ObservedPR, ...] = ()
    extra_resources: tuple[ResourceRef, ...] = ()


@dataclass(frozen=True, slots=True)
class WipPolicy:
    """Policy governing work-in-progress caps and agent root confinement."""

    agent_root: str
    max_awaiting_review: int = 4


@dataclass(frozen=True, slots=True)
class Drift:
    """One detected difference between desired/recorded state and observed reality."""

    kind: DriftKind
    target: str
    detail: str
    lane_id: str | None = None
    unpushed_count: int = 0
    clean: bool = True
    screen_snippet: str | None = None


@dataclass(frozen=True, slots=True)
class PlanAction:
    """One concrete action in a dry-run or --apply plan."""

    kind: ActionKind
    target: str
    reason: str
    lane_id: str | None = None
    host: str | None = None
    handoff: Handoff | None = None


@dataclass(frozen=True, slots=True)
class ReconcileResult:
    """Pure output of reconciling recorded lanes against an ObservedWorld."""

    drifts: tuple[Drift, ...]
    awaiting_human_review: int
    wip_cap: int
