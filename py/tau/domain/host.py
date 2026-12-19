"""Pure domain logic for Hosts as Desired State (TEP-8)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from tau.contracts.host import (
    CheckOutcome,
    FailureCause,
    PushCheckResult,
    RoleMergeResult,
    RoleSpec,
    UnpushedWorkPlan,
)

EXIT_CODE_BY_OUTCOME: Mapping[CheckOutcome, int] = {
    CheckOutcome.CLEAN: 0,
    CheckOutcome.PROBE_FAILED: 1,
    CheckOutcome.INVALID_INPUT: 2,
    CheckOutcome.DRIFT: 4,
}

REPEAT_ISSUE_THRESHOLD = 2

DEFAULT_WORKER_COLOR_PALETTE: tuple[str, ...] = (
    "#0f172a",
    "#1e293b",
    "#1e1b4b",
    "#14532d",
    "#451a03",
    "#4c0519",
)


def exit_code_for_outcome(outcome: CheckOutcome) -> int:
    """Map a CheckOutcome to its canonical CLI exit code."""
    return EXIT_CODE_BY_OUTCOME[outcome]


def validate_host_name(host: str) -> str | None:
    """Return an error string if the host name is invalid, else None."""
    cleaned = host.strip()
    if not cleaned:
        return "host name must not be empty"
    if any(ch.isspace() for ch in cleaned):
        return f"host name must not contain whitespace: {host!r}"
    return None


def _apply_guarantees_and_overrides(
    role: RoleSpec,
    merged_settings: dict[str, object],
    owners: dict[str, str],
    guarantees: dict[str, str],
) -> str | None:
    for key, reason in role.guarantees.items():
        if not reason.strip():
            return f"role {role.name!r} declares guarantee for {key!r} with an empty reason"
        guarantees[key] = reason

    for key, override in role.overrides.items():
        if not override.reason.strip():
            return f"role {role.name!r} declares override for {key!r} with an empty reason"
        if key in guarantees:
            return f"role {role.name!r} cannot override guaranteed key {key!r} ({guarantees[key]})"
        merged_settings[key] = override.value
        owners[key] = role.name
    return None


def _merge_single_role(
    role: RoleSpec,
    merged_settings: dict[str, object],
    owners: dict[str, str],
    guarantees: dict[str, str],
) -> str | None:
    err = _apply_guarantees_and_overrides(role, merged_settings, owners, guarantees)
    if err is not None:
        return err

    for key, value in role.settings.items():
        if key in role.overrides:
            continue
        if key in merged_settings:
            return (
                f"undeclared same-key conflict on {key!r} between roles "
                f"{owners[key]!r} and {role.name!r}"
            )
        merged_settings[key] = value
        owners[key] = role.name
    return None


def merge_roles(roles: Sequence[RoleSpec]) -> RoleMergeResult:
    """Merge host roles enforcing REQ-7 / #297 invariants."""
    merged_settings: dict[str, object] = {}
    owners: dict[str, str] = {}
    guarantees: dict[str, str] = {}
    packages: set[str] = set()
    privileged_keys: set[str] = set()
    read_only_probes: dict[str, str] = {}

    for role in roles:
        err = _merge_single_role(role, merged_settings, owners, guarantees)
        if err is not None:
            return RoleMergeResult(outcome=CheckOutcome.INVALID_INPUT, error=err)
        packages.update(role.packages)
        privileged_keys.update(role.privileged_keys)
        read_only_probes.update(role.read_only_probes)

    return RoleMergeResult(
        outcome=CheckOutcome.CLEAN,
        settings=merged_settings,
        packages=frozenset(packages),
        guarantees=guarantees,
        privileged_keys=frozenset(privileged_keys),
        read_only_probes=read_only_probes,
    )


def missing_read_only_probes(
    privileged_keys: frozenset[str],
    read_only_probes: Mapping[str, str],
) -> tuple[str, ...]:
    """Return sorted privileged keys that lack a non-empty read-only probe (REQ-5)."""
    return tuple(
        sorted(key for key in privileged_keys if not read_only_probes.get(key, "").strip())
    )


def allow_privileged_apply(*, interactive: bool, needs_privilege: bool) -> bool:
    """Privileged apply is allowed only in an interactive human session (REQ-5)."""
    return not needs_privilege or interactive


_FAILURE_PATTERNS: tuple[tuple[tuple[str, ...], FailureCause], ...] = (
    (
        (
            "unreachable",
            "connection refused",
            "timed out",
            "could not resolve hostname",
            "ssh",
        ),
        FailureCause.SSH_UNREACHABLE,
    ),
    (
        ("authentication failed", "could not read username", "credential"),
        FailureCause.CREDENTIAL_ERROR,
    ),
    (("sudo", "become", "permission denied"), FailureCause.PRIVILEGE_REQUIRED),
)


def classify_failure(stderr: str, stdout: str = "") -> FailureCause:
    """Classify a failed host probe or Ansible invocation into a FailureCause (REQ-8)."""
    combined = f"{stderr}\n{stdout}".lower()
    for tokens, cause in _FAILURE_PATTERNS:
        if any(token in combined for token in tokens):
            return cause
    return FailureCause.ANSIBLE_ERROR if combined.strip() else FailureCause.UNKNOWN


def record_failure_and_should_open_issue(
    prior_counts: Mapping[FailureCause, int],
    cause: FailureCause,
) -> tuple[dict[FailureCause, int], bool]:
    """Increment the failure count for `cause` and return whether to open an issue (REQ-8)."""
    updated = dict(prior_counts)
    new_count = updated.get(cause, 0) + 1
    updated[cause] = new_count
    return updated, new_count >= REPEAT_ISSUE_THRESHOLD


def plan_unpushed_work_detection(available_events: Sequence[str]) -> UnpushedWorkPlan:
    """Select event-first unpushed-work detection when events exist, else backstop (REQ-9)."""
    supported = tuple(e for e in ("SessionEnd", "pre-push") if e in available_events)
    if supported:
        return UnpushedWorkPlan(mode="event_first", events=supported, backstop_scheduled=True)
    return UnpushedWorkPlan(mode="backstop", events=(), backstop_scheduled=True)


def evaluate_git_push_credentials(*, has_credentials: bool, remote: str) -> PushCheckResult:
    """Fail loud when a git push is attempted without active credentials (REQ-9)."""
    if has_credentials:
        return PushCheckResult(ok=True, exit_code=0, diagnostic="")
    return PushCheckResult(
        ok=False,
        exit_code=128,
        diagnostic=f"credential error: no active git credentials configured for remote {remote!r}",
    )


def resolve_worker_color_palette(overlay_cycle: Sequence[str] | None) -> tuple[str, ...]:
    """Return the overlay-supplied colour cycle or fall back to tau's generic default palette."""
    if overlay_cycle:
        cleaned = tuple(c.strip() for c in overlay_cycle if c.strip())
        if cleaned:
            return cleaned
    return DEFAULT_WORKER_COLOR_PALETTE
