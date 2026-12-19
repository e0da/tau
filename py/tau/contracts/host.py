"""Host desired-state contracts (TEP-8)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from types import MappingProxyType
from typing import Literal, Protocol

_EMPTY_OBJ_MAP: Mapping[str, object] = MappingProxyType({})
_EMPTY_STR_MAP: Mapping[str, str] = MappingProxyType({})
_EMPTY_OVERRIDE_MAP: Mapping[str, RoleOverride] = MappingProxyType({})


class CheckOutcome(StrEnum):
    """Canonical host desired-state outcome classification."""

    CLEAN = "Clean"
    PROBE_FAILED = "ProbeFailed"
    INVALID_INPUT = "InvalidInput"
    DRIFT = "Drift"


class FailureCause(StrEnum):
    """Classified failure causes for host operations (REQ-8)."""

    SSH_UNREACHABLE = "ssh_unreachable"
    MISSING_READ_ONLY_PROBE = "missing_read_only_probe"
    PRIVILEGE_REQUIRED = "privilege_required"
    ANSIBLE_ERROR = "ansible_error"
    CREDENTIAL_ERROR = "credential_error"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class RoleOverride:
    """Explicit override declaration for a non-guaranteed role key."""

    value: object
    reason: str


@dataclass(frozen=True, slots=True)
class RoleSpec:
    """Declarative role metadata participating in host role-key merge."""

    name: str
    settings: Mapping[str, object] = _EMPTY_OBJ_MAP
    guarantees: Mapping[str, str] = _EMPTY_STR_MAP
    overrides: Mapping[str, RoleOverride] = _EMPTY_OVERRIDE_MAP
    packages: tuple[str, ...] = ()
    privileged_keys: frozenset[str] = frozenset()
    read_only_probes: Mapping[str, str] = _EMPTY_STR_MAP


@dataclass(frozen=True, slots=True)
class RoleMergeResult:
    """Outcome of merging roles for a host (REQ-7 / #297)."""

    outcome: CheckOutcome
    settings: Mapping[str, object] = _EMPTY_OBJ_MAP
    packages: frozenset[str] = frozenset()
    guarantees: Mapping[str, str] = _EMPTY_STR_MAP
    privileged_keys: frozenset[str] = frozenset()
    read_only_probes: Mapping[str, str] = _EMPTY_STR_MAP
    error: str | None = None


@dataclass(frozen=True, slots=True)
class DiffEntry:
    """A single before/after diff entry from an unprivileged plan."""

    key: str
    before: str
    after: str


@dataclass(frozen=True, slots=True)
class HostPlan:
    """Result of an unprivileged `tau host plan <host>` run."""

    host: str
    outcome: CheckOutcome
    changes: tuple[DiffEntry, ...] = ()
    used_become: bool = False
    password_stored_or_piped: bool = False
    retries: int = 0
    cause: FailureCause | None = None
    message: str = ""


@dataclass(frozen=True, slots=True)
class HostCheckResult:
    """Result of an unprivileged `tau host check <host>` run."""

    host: str
    outcome: CheckOutcome
    changed_count: int = 0
    used_become: bool = False
    retries: int = 0
    cause: FailureCause | None = None
    message: str = ""
    issue_opened: bool = False


@dataclass(frozen=True, slots=True)
class HostApplyResult:
    """Result of a `tau host apply <host>` run."""

    host: str
    outcome: CheckOutcome
    changed_count: int = 0
    used_become: bool = False
    used_ask_become_pass: bool = False
    password_stored_or_piped: bool = False
    retries: int = 0
    cause: FailureCause | None = None
    message: str = ""


@dataclass(frozen=True, slots=True)
class UnpushedWorkPlan:
    """Event-first unpushed-work detection plan (REQ-9)."""

    mode: Literal["event_first", "backstop"]
    events: tuple[str, ...]
    backstop_scheduled: bool


@dataclass(frozen=True, slots=True)
class PushCheckResult:
    """Result of validating a git push credential check (REQ-9)."""

    ok: bool
    exit_code: int
    diagnostic: str


class HostDriver(Protocol):
    """Port for driving host desired-state convergence (Ansible)."""

    def plan(
        self,
        host: str,
        *,
        playbook: Path | None = None,
        inventory: Path | None = None,
    ) -> HostPlan: ...

    def check(
        self,
        host: str,
        *,
        playbook: Path | None = None,
        inventory: Path | None = None,
    ) -> HostCheckResult: ...

    def apply(
        self,
        host: str,
        *,
        interactive: bool,
        needs_privilege: bool,
        playbook: Path | None = None,
        inventory: Path | None = None,
    ) -> HostApplyResult: ...


class IssueReporter(Protocol):
    """Port for opening tracking issues on repeated host check failures."""

    def open_failure_issue(
        self,
        *,
        host: str,
        cause: FailureCause,
        count: int,
        message: str,
    ) -> str: ...
