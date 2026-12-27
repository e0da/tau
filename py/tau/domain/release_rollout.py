"""Pure zero-I/O domain engine for push-release to pull-reconciled fleet rollout (#780).

Enforces all six Model 0027 formal safety invariants across staged fleet targets:
1. Stage gating: stage k > 1 never advances until every prior-stage target has
   committed >= release as last_known_good, is healthy on that release, and has
   not quarantined the release.
2. Channel filter: channel="stable" rejects prerelease artifacts.
3. Attestation required: targets requiring attestation (always true for stable)
   reject unattested artifacts.
4. Monotonicity: never silently downgrades below last_known_good; returns noop
   when already healthy on the target release.
5. Quarantine zero-thrash: quarantined releases are skipped on retry without
   re-attempting.
6. Atomic probe rollback: failed health probes restore last_known_good and
   quarantine the broken release.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from tau.contracts.system_model import RolloutPolicySpec, RolloutTargetSpec

RolloutAction = Literal["noop", "advance", "hold", "rollback", "skip_quarantined", "reject"]

_SEMVER_RE = re.compile(
    r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
    r"(?:-((?:0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*)"
    r"(?:\.(?:0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*))*))?\Z"
)

_BLOCKED_ACTIONS: frozenset[RolloutAction] = frozenset(
    {"hold", "reject", "skip_quarantined", "rollback"}
)


@dataclass(frozen=True)
class ParsedReleaseVersion:
    """Normalized SemVer 2.0.0 release version."""

    version: str
    semver: tuple[int, int, int]
    prerelease: bool
    prerelease_identifiers: tuple[str, ...] = ()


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
class RolloutDecision:
    """Deterministic reconciliation or health-probe outcome for one target."""

    target_id: str
    action: RolloutAction
    target_release: str | None
    next_state: TargetRolloutState
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class RolloutPlan:
    """Fleet-wide reconciliation plan across all targets in a rollout policy."""

    release: str
    decisions: tuple[RolloutDecision, ...]
    blocked_stages: tuple[int, ...]
    summary: str


def parse_release_version(tag_or_version: str) -> ParsedReleaseVersion:
    """Parse a strict SemVer release tag or version string.

    Accepts optional ``tau/v`` or ``v`` prefix and distinguishes stable
    ``(major, minor, patch)`` releases from ``-rc.*`` / prerelease versions.
    Raises ``ValueError`` on malformed input.
    """
    if not tag_or_version:
        raise ValueError("release version must be a non-empty string")

    if tag_or_version.startswith("tau/v"):
        body = tag_or_version[5:]
    elif tag_or_version.startswith("v"):
        body = tag_or_version[1:]
    else:
        body = tag_or_version

    match = _SEMVER_RE.fullmatch(body)
    if match is None:
        raise ValueError(f"malformed SemVer release version: {tag_or_version!r}")

    major, minor, patch = int(match.group(1)), int(match.group(2)), int(match.group(3))
    prerelease_raw = match.group(4)
    prerelease_ids = tuple(prerelease_raw.split(".")) if prerelease_raw is not None else ()
    return ParsedReleaseVersion(
        version=body,
        semver=(major, minor, patch),
        prerelease=prerelease_raw is not None,
        prerelease_identifiers=prerelease_ids,
    )


def build_release_artifact(
    tag_or_version: str,
    *,
    attested: bool,
    digest: str,
) -> ReleaseArtifact:
    """Construct a validated ``ReleaseArtifact`` from a tag or version string."""
    parsed = parse_release_version(tag_or_version)
    return ReleaseArtifact(
        version=parsed.version,
        semver=parsed.semver,
        prerelease=parsed.prerelease,
        attested=attested,
        digest=digest,
    )


def _compare_prerelease_id(left: str, right: str) -> int:
    if left == right:
        return 0
    left_num = left.isdigit()
    right_num = right.isdigit()
    if left_num and right_num:
        return -1 if int(left) < int(right) else 1
    if left_num != right_num:
        return -1 if left_num else 1
    return -1 if left < right else 1


def _compare_prerelease_tuples(
    left: tuple[str, ...],
    right: tuple[str, ...],
) -> int:
    for a, b in zip(left, right, strict=False):
        cmp = _compare_prerelease_id(a, b)
        if cmp != 0:
            return cmp
    if len(left) == len(right):
        return 0
    return -1 if len(left) < len(right) else 1


def compare_release_versions(
    left: ParsedReleaseVersion,
    right: ParsedReleaseVersion,
) -> int:
    """Compare two parsed SemVer versions (-1 if left < right, 0 if equal, 1 if left > right)."""
    if left.semver != right.semver:
        return -1 if left.semver < right.semver else 1
    if left.prerelease != right.prerelease:
        return -1 if left.prerelease else 1
    if not left.prerelease:
        return 0
    return _compare_prerelease_tuples(left.prerelease_identifiers, right.prerelease_identifiers)


def _empty_state(target_id: str) -> TargetRolloutState:
    return TargetRolloutState(
        target_id=target_id,
        current_release="",
        last_known_good="",
        healthy=False,
        quarantined_releases=frozenset(),
    )


def _decision(
    target_id: str,
    action: RolloutAction,
    target_release: str | None,
    next_state: TargetRolloutState,
    reasons: tuple[str, ...],
) -> RolloutDecision:
    return RolloutDecision(
        target_id=target_id,
        action=action,
        target_release=target_release,
        next_state=next_state,
        reasons=reasons,
    )


def _normalize_quarantined(quarantined: frozenset[str]) -> frozenset[str]:
    normalized: set[str] = set()
    for entry in quarantined:
        try:
            normalized.add(parse_release_version(entry).version)
        except ValueError:
            normalized.add(entry)
    return frozenset(normalized)


def _validate_release_artifact(release: ReleaseArtifact) -> tuple[ParsedReleaseVersion | None, str]:
    try:
        parsed = parse_release_version(release.version)
    except ValueError as exc:
        return None, str(exc)
    if parsed.semver != release.semver:
        return None, (
            f"release semver mismatch for {release.version!r}: "
            f"expected {parsed.semver}, got {release.semver}"
        )
    if parsed.prerelease != release.prerelease:
        return None, (
            f"release prerelease flag mismatch for {release.version!r}: "
            f"expected {parsed.prerelease}, got {release.prerelease}"
        )
    return parsed, ""


def _check_artifact_policy(
    target: RolloutTargetSpec,
    release: ReleaseArtifact,
) -> list[str]:
    reasons: list[str] = []
    if target.channel == "stable" and release.prerelease:
        reasons.append(f"stable channel target {target.id} rejects prerelease {release.version}")
    require_attestation = target.require_attestation or target.channel == "stable"
    if require_attestation and not release.attested:
        reasons.append(f"target {target.id} requires an attested artifact for {release.version}")
    return reasons


def _check_prior_target_version(
    prior: RolloutTargetSpec,
    parsed_release: ParsedReleaseVersion,
    prior_state: TargetRolloutState,
) -> str | None:
    try:
        prior_lkg = parse_release_version(prior_state.last_known_good)
        prior_current = parse_release_version(prior_state.current_release)
    except ValueError as exc:
        return f"prior stage {prior.stage} target {prior.id} has invalid version state: {exc}"

    if compare_release_versions(prior_lkg, parsed_release) < 0:
        return (
            f"prior stage {prior.stage} target {prior.id} last_known_good "
            f"{prior_lkg.version} is behind {parsed_release.version}"
        )

    # Prior stage committed >= release as LKG. Hold if it is unhealthy unless
    # it is actively probing a strictly newer release after committing >= release.
    if not prior_state.healthy and compare_release_versions(prior_current, parsed_release) <= 0:
        return (
            f"prior stage {prior.stage} target {prior.id} is unhealthy on {prior_current.version}"
        )
    return None


def _check_prior_stages(
    policy: RolloutPolicySpec,
    target: RolloutTargetSpec,
    parsed_release: ParsedReleaseVersion,
    states: Mapping[str, TargetRolloutState],
) -> list[str]:
    if not policy.require_prior_stage_healthy or target.stage <= 1:
        return []

    prior_targets = sorted(
        (spec for spec in policy.targets.values() if spec.stage < target.stage),
        key=lambda spec: (spec.stage, spec.id),
    )
    reasons: list[str] = []
    for prior in prior_targets:
        prior_state = states.get(prior.id)
        if prior_state is None:
            reason: str | None = f"prior stage {prior.stage} target {prior.id} has missing state"
        elif prior_state.target_id != prior.id:
            reason = (
                f"prior stage {prior.stage} target {prior.id} has mismatched state target_id "
                f"{prior_state.target_id!r}"
            )
        elif parsed_release.version in _normalize_quarantined(prior_state.quarantined_releases):
            reason = (
                f"prior stage {prior.stage} target {prior.id} quarantined {parsed_release.version}"
            )
        else:
            reason = _check_prior_target_version(prior, parsed_release, prior_state)
        if reason is not None:
            reasons.append(reason)
    return reasons


@dataclass(frozen=True)
class _ValidatedReconcileInputs:
    target: RolloutTargetSpec
    state: TargetRolloutState
    parsed_release: ParsedReleaseVersion
    parsed_current: ParsedReleaseVersion
    parsed_lkg: ParsedReleaseVersion


def _validate_target_and_state(
    policy: RolloutPolicySpec,
    target_id: str,
    states: Mapping[str, TargetRolloutState],
) -> tuple[RolloutTargetSpec, TargetRolloutState] | RolloutDecision:
    target = policy.targets.get(target_id)
    state = states.get(target_id)
    if target is None:
        return _decision(
            target_id,
            "reject",
            None,
            state if state is not None else _empty_state(target_id),
            (f"unknown rollout target: {target_id}",),
        )
    if state is None:
        return _decision(
            target_id,
            "reject",
            None,
            _empty_state(target_id),
            (f"missing rollout state for target: {target_id}",),
        )
    if state.target_id != target_id:
        return _decision(
            target_id,
            "reject",
            None,
            state,
            (f"state target_id {state.target_id!r} does not match {target_id!r}",),
        )
    return target, state


def _validate_reconcile_inputs(
    policy: RolloutPolicySpec,
    target_id: str,
    release: ReleaseArtifact,
    states: Mapping[str, TargetRolloutState],
) -> _ValidatedReconcileInputs | RolloutDecision:
    target_and_state = _validate_target_and_state(policy, target_id, states)
    if isinstance(target_and_state, RolloutDecision):
        return target_and_state
    target, state = target_and_state

    parsed_release, release_err = _validate_release_artifact(release)
    if parsed_release is None:
        return _decision(target_id, "reject", None, state, (release_err,))

    try:
        parsed_current = parse_release_version(state.current_release)
        parsed_lkg = parse_release_version(state.last_known_good)
    except ValueError as exc:
        result: _ValidatedReconcileInputs | RolloutDecision = _decision(
            target_id,
            "reject",
            None,
            state,
            (f"invalid rollout state version for {target_id}: {exc}",),
        )
    else:
        result = _ValidatedReconcileInputs(
            target=target,
            state=state,
            parsed_release=parsed_release,
            parsed_current=parsed_current,
            parsed_lkg=parsed_lkg,
        )
    return result


def _check_monotonic_and_health(
    policy: RolloutPolicySpec,
    inputs: _ValidatedReconcileInputs,
) -> RolloutDecision | None:
    target_id = inputs.target.id
    state = inputs.state
    parsed_release = inputs.parsed_release
    parsed_lkg = inputs.parsed_lkg
    lkg_cmp = compare_release_versions(parsed_release, parsed_lkg)

    if compare_release_versions(parsed_release, inputs.parsed_current) == 0 and state.healthy:
        decision: RolloutDecision | None = _decision(
            target_id,
            "noop",
            parsed_release.version,
            state,
            (f"target {target_id} already healthy on {parsed_release.version}",),
        )
    elif policy.require_monotonic_semver and lkg_cmp < 0:
        decision = _decision(
            target_id,
            "reject",
            None,
            state,
            (
                f"release {parsed_release.version} is older than last_known_good "
                f"{parsed_lkg.version}",
            ),
        )
    elif not state.healthy:
        decision = _decision(
            target_id,
            "hold",
            None,
            state,
            (f"target {target_id} is unhealthy; awaiting health probe resolution",),
        )
    elif policy.require_monotonic_semver and lkg_cmp == 0:
        decision = _decision(
            target_id,
            "reject",
            None,
            state,
            (
                f"release {parsed_release.version} does not strictly advance last_known_good "
                f"{parsed_lkg.version}",
            ),
        )
    else:
        decision = None
    return decision


def _plan_validated_reconcile(
    policy: RolloutPolicySpec,
    validated: _ValidatedReconcileInputs,
    release: ReleaseArtifact,
    states: Mapping[str, TargetRolloutState],
) -> RolloutDecision:
    target_id = validated.target.id
    artifact_errors = _check_artifact_policy(validated.target, release)
    quarantined = _normalize_quarantined(validated.state.quarantined_releases)
    if artifact_errors:
        return _decision(target_id, "reject", None, validated.state, tuple(artifact_errors))
    if validated.parsed_release.version in quarantined:
        return _decision(
            target_id,
            "skip_quarantined",
            None,
            validated.state,
            (f"release {validated.parsed_release.version} is quarantined on {target_id}",),
        )
    guard_decision = _check_monotonic_and_health(policy, validated)
    if guard_decision is not None:
        return guard_decision
    prior_reasons = _check_prior_stages(policy, validated.target, validated.parsed_release, states)
    if prior_reasons:
        outcome = _decision(target_id, "hold", None, validated.state, tuple(prior_reasons))
    else:
        next_state = TargetRolloutState(
            target_id=target_id,
            current_release=validated.parsed_release.version,
            last_known_good=validated.parsed_lkg.version,
            healthy=False,
            quarantined_releases=quarantined,
        )
        outcome = _decision(
            target_id,
            "advance",
            validated.parsed_release.version,
            next_state,
            (
                f"advancing {target_id} from {validated.parsed_current.version} to "
                f"{validated.parsed_release.version} pending health probe",
            ),
        )
    return outcome


def plan_target_reconcile(
    policy: RolloutPolicySpec,
    target_id: str,
    release: ReleaseArtifact,
    states: Mapping[str, TargetRolloutState],
) -> RolloutDecision:
    """Compute the deterministic reconciliation decision for a single target."""
    validated = _validate_reconcile_inputs(policy, target_id, release, states)
    if isinstance(validated, RolloutDecision):
        return validated
    return _plan_validated_reconcile(policy, validated, release, states)


def _apply_probe_pass(
    parsed_attempted: ParsedReleaseVersion,
    parsed_current: ParsedReleaseVersion,
    parsed_lkg: ParsedReleaseVersion,
    state: TargetRolloutState,
    quarantined: frozenset[str],
) -> RolloutDecision:
    target_id = state.target_id
    if compare_release_versions(parsed_attempted, parsed_lkg) < 0:
        return _decision(
            target_id,
            "reject",
            None,
            state,
            (
                f"refusing to commit probe for {parsed_attempted.version} older than "
                f"last_known_good {parsed_lkg.version}",
            ),
        )
    if parsed_attempted.version in quarantined:
        return _decision(
            target_id,
            "reject",
            None,
            state,
            (f"refusing to commit quarantined release {parsed_attempted.version}",),
        )

    committed_state = TargetRolloutState(
        target_id=target_id,
        current_release=parsed_attempted.version,
        last_known_good=parsed_attempted.version,
        healthy=True,
        quarantined_releases=quarantined,
    )
    already_committed = (
        state.healthy
        and parsed_current.version == parsed_attempted.version
        and parsed_attempted.version == parsed_lkg.version
    )
    action: RolloutAction = "noop" if already_committed else "advance"
    reason = (
        f"target {target_id} already healthy on committed {parsed_attempted.version}"
        if already_committed
        else f"health probe passed; committed {parsed_attempted.version} as last_known_good"
    )
    return _decision(target_id, action, parsed_attempted.version, committed_state, (reason,))


def _apply_probe_fail(
    target_id: str,
    parsed_attempted: ParsedReleaseVersion,
    parsed_lkg: ParsedReleaseVersion,
    quarantined: frozenset[str],
) -> RolloutDecision:
    is_lkg = parsed_attempted.version == parsed_lkg.version
    next_quarantined = (
        quarantined if is_lkg else quarantined | frozenset({parsed_attempted.version})
    )
    rolled_back_state = TargetRolloutState(
        target_id=target_id,
        current_release=parsed_lkg.version,
        last_known_good=parsed_lkg.version,
        healthy=True,
        quarantined_releases=next_quarantined,
    )
    reason = (
        f"health probe failed for last_known_good {parsed_lkg.version}; "
        f"retained {parsed_lkg.version} without quarantining"
        if is_lkg
        else f"health probe failed for {parsed_attempted.version}; rolled back to "
        f"{parsed_lkg.version} and quarantined {parsed_attempted.version}"
    )
    return _decision(
        target_id,
        "rollback",
        parsed_lkg.version,
        rolled_back_state,
        (reason,),
    )


def apply_probe_outcome(
    target_id: str,
    attempted_release: str,
    state: TargetRolloutState,
    *,
    probe_passed: bool,
) -> RolloutDecision:
    """Apply a post-switch health probe result, committing LKG or rolling back + quarantining."""
    if state.target_id != target_id:
        return _decision(
            target_id,
            "reject",
            None,
            state,
            (f"state target_id {state.target_id!r} does not match {target_id!r}",),
        )

    try:
        parsed_attempted = parse_release_version(attempted_release)
        parsed_current = parse_release_version(state.current_release)
        parsed_lkg = parse_release_version(state.last_known_good)
    except ValueError as exc:
        return _decision(
            target_id,
            "reject",
            None,
            state,
            (f"invalid version in probe outcome for {target_id}: {exc}",),
        )

    quarantined = _normalize_quarantined(state.quarantined_releases)
    if probe_passed:
        return _apply_probe_pass(parsed_attempted, parsed_current, parsed_lkg, state, quarantined)
    return _apply_probe_fail(target_id, parsed_attempted, parsed_lkg, quarantined)


def render_rollout_summary(plan: RolloutPlan) -> str:
    """Render a deterministic human-readable summary of a rollout plan."""
    counts: dict[str, int] = {}
    for decision in plan.decisions:
        counts[decision.action] = counts.get(decision.action, 0) + 1
    counts_str = (
        ", ".join(f"{action}={counts[action]}" for action in sorted(counts))
        if counts
        else "no_targets"
    )
    blocked_str = (
        ",".join(str(stage) for stage in plan.blocked_stages) if plan.blocked_stages else "none"
    )
    lines = [f"Rollout {plan.release}: {counts_str} (blocked_stages={blocked_str})"]
    for decision in plan.decisions:
        rel_str = decision.target_release if decision.target_release is not None else "none"
        reason_str = "; ".join(decision.reasons)
        lines.append(f"- {decision.target_id}: {decision.action} ({rel_str}) - {reason_str}")
    return "\n".join(lines)


def plan_rollout_wave(
    policy: RolloutPolicySpec,
    release: ReleaseArtifact,
    states: Mapping[str, TargetRolloutState],
) -> RolloutPlan:
    """Evaluate a release artifact across all targets in a rollout policy in stage order."""
    ordered_targets = sorted(
        policy.targets.values(),
        key=lambda spec: (spec.stage, spec.id),
    )
    decisions = tuple(
        plan_target_reconcile(policy, spec.id, release, states) for spec in ordered_targets
    )
    blocked_stages = tuple(
        sorted(
            {policy.targets[d.target_id].stage for d in decisions if d.action in _BLOCKED_ACTIONS}
        )
    )
    try:
        release_label = parse_release_version(release.version).version
    except ValueError:
        release_label = release.version

    draft = RolloutPlan(
        release=release_label,
        decisions=decisions,
        blocked_stages=blocked_stages,
        summary="",
    )
    return RolloutPlan(
        release=draft.release,
        decisions=draft.decisions,
        blocked_stages=draft.blocked_stages,
        summary=render_rollout_summary(draft),
    )
