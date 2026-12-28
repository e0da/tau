"""Application use cases for staged fleet release rollout (`tau rollout`, #780)."""

from __future__ import annotations

import json
import sys
from collections.abc import Callable, Sequence
from typing import Any

from tau.contracts.journal import EventStreamFn, GithubWakeEvent, JournalError
from tau.contracts.rollout import (
    ReleaseArtifact,
    RolloutError,
    RolloutExecutor,
    RolloutStore,
    TargetRolloutState,
)
from tau.contracts.system_model import RolloutPolicySpec, SystemModelPort
from tau.domain.event_watch import (
    ROLLOUT_WATCH_EVENT_TYPES,
    WATCH_TIMEOUT_EXIT,
    extract_release_tag,
    format_watch_event_line,
    format_watch_event_payload,
    matches_watch_filter,
    normalize_watch_wakes,
    validate_watch_args,
)
from tau.domain.release_rollout import (
    RolloutDecision,
    apply_probe_outcome,
    parse_release_version,
    plan_rollout_wave,
    plan_target_reconcile,
)


def _load_policy(system_model: SystemModelPort, policy_id: str) -> RolloutPolicySpec:
    model = system_model.load_model()
    policy = model.rollout_policies.get(policy_id)
    if policy is None:
        raise RolloutError(f"Unknown rollout policy: {policy_id!r}")
    return policy


def _state_to_dict(state: TargetRolloutState | None) -> dict[str, Any] | None:
    if state is None:
        return None
    return {
        "target_id": state.target_id,
        "current_release": state.current_release,
        "last_known_good": state.last_known_good,
        "healthy": state.healthy,
        "quarantined_releases": sorted(state.quarantined_releases),
    }


def _decision_to_dict(decision: RolloutDecision) -> dict[str, Any]:
    return {
        "target_id": decision.target_id,
        "action": decision.action,
        "target_release": decision.target_release,
        "reasons": list(decision.reasons),
        "next_state": _state_to_dict(decision.next_state),
    }


def _emit(payload: dict[str, Any], human_lines: list[str], *, as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, indent=2))
    else:
        print("\n".join(human_lines))


def status(
    policy_id: str,
    *,
    system_model: SystemModelPort,
    store: RolloutStore,
    as_json: bool = False,
) -> int:
    """Display current rollout state for every target in a policy."""
    try:
        policy = _load_policy(system_model, policy_id)
        states = store.load_states(policy_id)
    except RolloutError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1

    ordered = sorted(policy.targets.values(), key=lambda spec: (spec.stage, spec.id))
    rows: list[dict[str, Any]] = []
    lines = [f"Policy {policy.id} ({len(ordered)} targets):"]
    for spec in ordered:
        state = states.get(spec.id)
        rows.append(
            {
                "target_id": spec.id,
                "stage": spec.stage,
                "kind": spec.kind,
                "channel": spec.channel,
                "state": _state_to_dict(state),
            }
        )
        if state is None:
            lines.append(f"- stage {spec.stage} {spec.id}: unseeded")
        else:
            health = "healthy" if state.healthy else "unhealthy"
            q = ",".join(sorted(state.quarantined_releases)) or "none"
            lines.append(
                f"- stage {spec.stage} {spec.id}: current={state.current_release} "
                f"lkg={state.last_known_good} {health} quarantined={q}"
            )
    _emit({"policy_id": policy.id, "targets": rows}, lines, as_json=as_json)
    return 0


def plan(
    policy_id: str,
    release: ReleaseArtifact,
    *,
    system_model: SystemModelPort,
    store: RolloutStore,
    as_json: bool = False,
) -> int:
    """Preview deterministic reconciliation decisions without mutating state."""
    try:
        policy = _load_policy(system_model, policy_id)
        states = store.load_states(policy_id)
    except RolloutError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1

    plan = plan_rollout_wave(policy, release, states)
    payload = {
        "policy_id": policy.id,
        "release": plan.release,
        "blocked_stages": list(plan.blocked_stages),
        "decisions": [_decision_to_dict(d) for d in plan.decisions],
        "summary": plan.summary,
    }
    _emit(payload, [plan.summary], as_json=as_json)
    return 0


def create(
    policy_id: str,
    target_id: str,
    version: str,
    *,
    system_model: SystemModelPort,
    store: RolloutStore,
    as_json: bool = False,
) -> int:
    """Seed initial healthy rollout state for a declared policy target."""
    try:
        policy = _load_policy(system_model, policy_id)
        if target_id not in policy.targets:
            raise RolloutError(f"Unknown target {target_id!r} in policy {policy_id!r}")
        parsed = parse_release_version(version)
        state = TargetRolloutState(
            target_id=target_id,
            current_release=parsed.version,
            last_known_good=parsed.version,
            healthy=True,
            quarantined_releases=frozenset(),
        )
        store.save_state(policy_id, state)
    except (RolloutError, ValueError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1

    payload = {"policy_id": policy.id, "seeded": _state_to_dict(state)}
    lines = [f"Seeded {policy.id}/{target_id} at {parsed.version} (healthy=True)"]
    _emit(payload, lines, as_json=as_json)
    return 0


def _reconcile_stage(  # noqa: PLR0913
    policy: RolloutPolicySpec,
    stage: int,
    release: ReleaseArtifact,
    states: dict[str, TargetRolloutState],
    *,
    store: RolloutStore,
    executor: RolloutExecutor,
    dry_run: bool,
) -> list[RolloutDecision]:
    stage_targets = sorted(
        (spec for spec in policy.targets.values() if spec.stage == stage),
        key=lambda spec: spec.id,
    )
    decisions: list[RolloutDecision] = []
    for target_spec in stage_targets:
        decision = plan_target_reconcile(policy, target_spec.id, release, states)
        if decision.action == "advance" and not dry_run:
            prior_state = states[target_spec.id]
            outcome = executor.apply_target(
                target_spec,
                release,
                previous_good=prior_state.last_known_good,
            )
            outcome_decision = apply_probe_outcome(
                target_spec.id,
                release.version,
                decision.next_state,
                probe_passed=outcome.applied and outcome.probe_passed,
            )
            if outcome.rollback_succeeded is False:
                unhealthy_state = TargetRolloutState(
                    target_id=target_spec.id,
                    current_release=outcome_decision.next_state.current_release,
                    last_known_good=prior_state.last_known_good,
                    healthy=False,
                    quarantined_releases=outcome_decision.next_state.quarantined_releases,
                )
                decision = RolloutDecision(
                    target_id=outcome_decision.target_id,
                    action="rollback"
                    if outcome_decision.action == "advance"
                    else outcome_decision.action,
                    target_release=outcome_decision.target_release,
                    next_state=unhealthy_state,
                    reasons=(
                        *outcome_decision.reasons,
                        f"rollback failed: {outcome.detail}",
                    ),
                )
            else:
                decision = outcome_decision
            store.save_state(policy.id, decision.next_state)
            states[target_spec.id] = decision.next_state
        decisions.append(decision)
    return decisions


def sync(  # noqa: PLR0913
    policy_id: str,
    release: ReleaseArtifact,
    *,
    system_model: SystemModelPort,
    store: RolloutStore,
    executor: RolloutExecutor,
    dry_run: bool = False,
    as_json: bool = False,
) -> int:
    """Execute staged fleet reconciliation with health-gated commit and rollback."""
    try:
        policy = _load_policy(system_model, policy_id)
        states = dict(store.load_states(policy_id))
        decisions: list[RolloutDecision] = []
        for stage in sorted({t.stage for t in policy.targets.values()}):
            decisions.extend(
                _reconcile_stage(
                    policy,
                    stage,
                    release,
                    states,
                    store=store,
                    executor=executor,
                    dry_run=dry_run,
                )
            )
    except RolloutError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1

    payload = {
        "policy_id": policy.id,
        "release": release.version,
        "dry_run": dry_run,
        "decisions": [_decision_to_dict(d) for d in decisions],
    }
    lines = [
        f"Reconcile {policy.id} -> {release.version} (dry_run={dry_run}):",
        *(
            f"- {d.target_id}: {d.action} ({d.target_release or 'none'}) - {'; '.join(d.reasons)}"
            for d in decisions
        ),
    ]
    _emit(payload, lines, as_json=as_json)

    if dry_run:
        return 1 if any(d.action == "reject" for d in decisions) else 0
    return 0 if all(d.action in ("advance", "noop") for d in decisions) else 1


def _emit_rollout_watch_event(
    event: GithubWakeEvent,
    *,
    reaction: dict[str, object] | None,
    as_json: bool,
) -> None:
    if as_json:
        print(json.dumps(format_watch_event_payload(event, reaction=reaction)), flush=True)
    else:
        print(format_watch_event_line(event, reaction=reaction), flush=True)


def _rollout_watch_reaction(
    event: GithubWakeEvent,
    *,
    plan_fn: Callable[[str], int] | None,
) -> tuple[dict[str, object] | None, bool]:
    if plan_fn is None or event.wake != "reconcile_release_rollout":
        return None, True
    tag = extract_release_tag(event)
    if tag is None:
        return None, True
    rc = plan_fn(tag)
    return {"version": tag, "rc": rc}, rc == 0


def _consume_rollout_watch_stream(  # noqa: PLR0913
    *,
    stream_fn: EventStreamFn,
    repo: str,
    wake_filter: frozenset[str] | None,
    since_seq: int | None,
    timeout_ms: int,
    limit: int | None,
    as_json: bool,
    plan_fn: Callable[[str], int] | None,
) -> int:
    stream_max = None if wake_filter is not None else limit
    matched = 0
    had_failure = False
    for event in stream_fn(
        repo=repo,
        events=ROLLOUT_WATCH_EVENT_TYPES,
        since_seq=since_seq,
        timeout_ms=timeout_ms,
        max_events=stream_max,
    ):
        if not matches_watch_filter(event, wakes=wake_filter):
            continue
        reaction, ok = _rollout_watch_reaction(event, plan_fn=plan_fn)
        had_failure = had_failure or not ok
        _emit_rollout_watch_event(event, reaction=reaction, as_json=as_json)
        matched += 1
        if limit is not None and matched >= limit:
            break
    if matched == 0:
        return WATCH_TIMEOUT_EXIT
    return 1 if had_failure else 0


def watch(  # noqa: PLR0913
    *,
    repo: str,
    wakes: Sequence[str] | None = None,
    since_seq: int | None = None,
    timeout_ms: int = 30_000,
    max_events: int | None = None,
    once: bool = False,
    plan: bool = False,
    as_json: bool = False,
    stream_fn: EventStreamFn | None = None,
    plan_fn: Callable[[str], int] | None = None,
) -> int:
    """Watch release/workflow SSE events and optionally trigger rollout planning (#786)."""
    try:
        cleaned_repo = validate_watch_args(
            repo=repo,
            pr_number=None,
            since_seq=since_seq,
            timeout_ms=timeout_ms,
            max_events=max_events,
        )
        wake_filter = normalize_watch_wakes(wakes)
        if stream_fn is None:
            raise ValueError("event stream is not configured")
        if plan and plan_fn is None:
            raise ValueError("plan_fn is required when plan is enabled")
        return _consume_rollout_watch_stream(
            stream_fn=stream_fn,
            repo=cleaned_repo,
            wake_filter=wake_filter,
            since_seq=since_seq,
            timeout_ms=timeout_ms,
            limit=1 if once else max_events,
            as_json=as_json,
            plan_fn=plan_fn if plan else None,
        )
    except (JournalError, RolloutError, ValueError, RuntimeError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
