"""Host desired-state application actions (TEP-8)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from tau.contracts.host import (
    CheckOutcome,
    FailureCause,
    HostApplyResult,
    HostCheckResult,
    HostDriver,
    HostPlan,
    IssueReporter,
    RoleSpec,
)
from tau.domain.host import (
    allow_privileged_apply,
    merge_roles,
    missing_read_only_probes,
    record_failure_and_should_open_issue,
    validate_host_name,
)


@dataclass(frozen=True, slots=True)
class HostRunOptions:
    """Optional playbook and inventory paths for a host run."""

    playbook: Path | None = None
    inventory: Path | None = None


def _validate_target_and_roles(
    target: str,
    roles: Sequence[RoleSpec],
    *,
    require_read_only_probes: bool,
) -> tuple[CheckOutcome, FailureCause | None, str] | None:
    result: tuple[CheckOutcome, FailureCause | None, str] | None = None
    host_err = validate_host_name(target)
    if host_err is not None:
        result = (CheckOutcome.INVALID_INPUT, None, host_err)
    elif roles:
        merged = merge_roles(roles)
        if merged.outcome is not CheckOutcome.CLEAN:
            result = (CheckOutcome.INVALID_INPUT, None, merged.error or "role merge failed")
        elif require_read_only_probes:
            missing = missing_read_only_probes(merged.privileged_keys, merged.read_only_probes)
            if missing:
                result = (
                    CheckOutcome.PROBE_FAILED,
                    FailureCause.MISSING_READ_ONLY_PROBE,
                    f"privileged keys lack read-only probes: {', '.join(missing)}",
                )
    return result


def plan(
    target: str,
    *,
    host_driver: HostDriver,
    roles: Sequence[RoleSpec] = (),
    options: HostRunOptions | None = None,
) -> HostPlan:
    """Plan desired-state changes for a host without privilege escalation."""
    opts = options or HostRunOptions()
    failure = _validate_target_and_roles(target, roles, require_read_only_probes=True)
    if failure is not None:
        outcome, cause, message = failure
        return HostPlan(host=target, outcome=outcome, cause=cause, message=message)
    return host_driver.plan(target, playbook=opts.playbook, inventory=opts.inventory)


def check(
    target: str,
    *,
    host_driver: HostDriver,
    roles: Sequence[RoleSpec] = (),
    prior_failures: Mapping[FailureCause, int] | None = None,
    issue_reporter: IssueReporter | None = None,
    options: HostRunOptions | None = None,
) -> HostCheckResult:
    """Check a host for drift without privilege escalation and escalate repeated failures."""
    opts = options or HostRunOptions()
    failure = _validate_target_and_roles(target, roles, require_read_only_probes=True)
    if failure is not None:
        outcome, cause, message = failure
        return HostCheckResult(host=target, outcome=outcome, cause=cause, message=message)
    result = host_driver.check(target, playbook=opts.playbook, inventory=opts.inventory)
    if result.outcome is CheckOutcome.PROBE_FAILED and result.cause is not None:
        updated_counts, should_open = record_failure_and_should_open_issue(
            prior_failures or {},
            result.cause,
        )
        if should_open and issue_reporter is not None:
            issue_reporter.open_failure_issue(
                host=target,
                cause=result.cause,
                count=updated_counts[result.cause],
                message=result.message,
            )
            return HostCheckResult(
                host=result.host,
                outcome=result.outcome,
                changed_count=result.changed_count,
                used_become=result.used_become,
                retries=result.retries,
                cause=result.cause,
                message=result.message,
                issue_opened=True,
            )
    return result


def apply(
    target: str,
    *,
    host_driver: HostDriver,
    interactive: bool = False,
    needs_privilege: bool = False,
    roles: Sequence[RoleSpec] = (),
    options: HostRunOptions | None = None,
) -> HostApplyResult:
    """Apply desired state to a host, enforcing interactive privilege discipline."""
    opts = options or HostRunOptions()
    failure = _validate_target_and_roles(target, roles, require_read_only_probes=False)
    if failure is not None:
        outcome, cause, message = failure
        return HostApplyResult(host=target, outcome=outcome, cause=cause, message=message)
    if not allow_privileged_apply(interactive=interactive, needs_privilege=needs_privilege):
        return HostApplyResult(
            host=target,
            outcome=CheckOutcome.PROBE_FAILED,
            used_become=False,
            used_ask_become_pass=False,
            password_stored_or_piped=False,
            retries=0,
            cause=FailureCause.PRIVILEGE_REQUIRED,
            message="privileged apply requires an interactive human session",
        )
    return host_driver.apply(
        target,
        interactive=interactive,
        needs_privilege=needs_privilege,
        playbook=opts.playbook,
        inventory=opts.inventory,
    )
