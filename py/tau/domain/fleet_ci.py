"""Pure zero-I/O state machine for the Model 0028 Fleet CI Reactor (#788)."""

from __future__ import annotations

from dataclasses import replace

from tau.contracts.fleet_ci import (
    ADMITTED_PR_ACTIONS,
    CiGenerationState,
    CiJobKey,
    CiLeaseConflictError,
    CiPrDeliveryDecision,
    CiReactorError,
    CiReactorPolicy,
    CiReactorState,
    CiTestOutcome,
    CiTrigger,
    CiWorkerState,
)

_FIRST_REREQUEST_GEN = 2


def external_id_for_generation(job_key: CiJobKey, gen_id: int) -> str:
    """Derive the deterministic Check Run correlation ID for a job generation."""
    return f"{job_key.repository_id}:{job_key.commit_sha}:{job_key.check_name}:gen:{gen_id}"


def init_reactor(
    job_key: CiJobKey,
    policy: CiReactorPolicy,
    workers: tuple[CiWorkerState, ...],
) -> CiReactorState:
    """Initialize a reactor state with validated, deterministically ordered workers."""
    if not workers:
        raise ValueError("reactor requires at least one worker")
    seen: set[str] = set()
    for worker in workers:
        if not worker.worker_id or worker.worker_id in seen:
            raise ValueError(f"invalid or duplicate worker_id: {worker.worker_id!r}")
        if worker.priority < 1:
            raise ValueError(f"worker priority must be >= 1: {worker.worker_id!r}")
        seen.add(worker.worker_id)
    ordered = tuple(sorted(workers, key=lambda w: (w.priority, w.worker_id)))
    return CiReactorState(job_key=job_key, policy=policy, workers=ordered)


def get_worker(state: CiReactorState, worker_id: str) -> CiWorkerState:
    """Return the worker state for ``worker_id`` or raise ``KeyError``."""
    for worker in state.workers:
        if worker.worker_id == worker_id:
            return worker
    raise KeyError(worker_id)


def get_generation(state: CiReactorState, gen_id: int) -> CiGenerationState:
    """Return the generation state for ``gen_id`` or raise ``KeyError``."""
    for gen in state.generations:
        if gen.gen_id == gen_id:
            return gen
    raise KeyError(gen_id)


def _replace_worker(state: CiReactorState, updated: CiWorkerState) -> tuple[CiWorkerState, ...]:
    return tuple(updated if w.worker_id == updated.worker_id else w for w in state.workers)


def _replace_generation(
    state: CiReactorState,
    updated: CiGenerationState,
) -> tuple[CiGenerationState, ...]:
    return tuple(updated if g.gen_id == updated.gen_id else g for g in state.generations)


def _finish_worker_lease(worker: CiWorkerState) -> CiWorkerState:
    next_avail = "paused" if worker.availability == "draining" else worker.availability
    return replace(worker, active_lease_epoch=0, availability=next_avail)


def _require_current_gen(state: CiReactorState) -> CiGenerationState:
    if state.current_gen < 1:
        raise CiReactorError("reactor has no active generation")
    return get_generation(state, state.current_gen)


def _require_live_lease(
    state: CiReactorState,
    worker_id: str,
    lease_epoch: int,
) -> tuple[CiGenerationState, CiWorkerState]:
    gen = _require_current_gen(state)
    worker = get_worker(state, worker_id)
    if gen.verdict != "none":
        raise CiLeaseConflictError(f"generation {gen.gen_id} already decided: {gen.verdict}")
    if lease_epoch <= 0 or gen.lease_owner != worker_id or gen.lease_epoch != lease_epoch:
        raise CiLeaseConflictError(
            f"stale lease submission for gen {gen.gen_id}: worker={worker_id}, epoch={lease_epoch}"
        )
    if worker.active_lease_epoch != lease_epoch:
        raise CiLeaseConflictError(
            f"worker {worker_id} active_lease_epoch {worker.active_lease_epoch} != {lease_epoch}"
        )
    if state.server_clock >= gen.lease_expires_at:
        raise CiLeaseConflictError(
            f"lease epoch {lease_epoch} expired at {gen.lease_expires_at} <= {state.server_clock}"
        )
    return gen, worker


def _apply_published_generation(
    state: CiReactorState,
    gen: CiGenerationState,
) -> CiReactorState:
    updated_gen = replace(gen, outbox_status="published")
    prev_published = state.gh_published_gen
    next_published = max(prev_published, gen.gen_id)
    # Compare against pre-update gh_published_gen to match Model 0028 ordering guard.
    next_gate = (
        gen.verdict
        if gen.gen_id >= prev_published and gen.gen_id == state.current_gen
        else state.gh_gate_status
    )
    return replace(
        state,
        generations=_replace_generation(state, updated_gen),
        gh_publish_order=(*state.gh_publish_order, gen.gen_id),
        gh_published_gen=next_published,
        gh_gate_status=next_gate,
    )


def is_worker_fresh(worker: CiWorkerState, now: int, heartbeat_ttl_ticks: int) -> bool:
    """Return True when ``worker`` has heartbeated within ``heartbeat_ttl_ticks``."""
    return (now - worker.last_heartbeat) <= heartbeat_ttl_ticks


def higher_tier_active_and_fresh(state: CiReactorState, worker_id: str) -> bool:
    """Return True when any strictly higher-priority worker is active and fresh."""
    me = get_worker(state, worker_id)
    return any(
        other.priority < me.priority
        and other.availability == "active"
        and is_worker_fresh(other, state.server_clock, state.policy.heartbeat_ttl_ticks)
        for other in state.workers
    )


def lease_is_expired(gen: CiGenerationState, now: int) -> bool:
    """Return True when ``gen`` holds a lease whose expiry tick has been reached."""
    return gen.lease_owner != "" and now >= gen.lease_expires_at


def worker_eligible_for_gen(state: CiReactorState, worker_id: str, gen_id: int) -> bool:
    """Evaluate Model 0028 worker claim eligibility including the priority grace window."""
    worker = get_worker(state, worker_id)
    gen = get_generation(state, gen_id)
    now = state.server_clock
    grace_elapsed = now >= gen.queued_at + state.policy.priority_grace_ticks
    return (
        worker.availability == "active"
        and is_worker_fresh(worker, now, state.policy.heartbeat_ttl_ticks)
        and worker.active_lease_epoch == 0
        and gen.verdict == "none"
        and (gen.lease_owner == "" or lease_is_expired(gen, now))
        and (not higher_tier_active_and_fresh(state, worker_id) or grace_elapsed)
    )


def any_prior_gen_uncertain(state: CiReactorState, gen_id: int) -> bool:
    """Return True when any earlier generation has an uncertain Check Run publish."""
    return any(g.gen_id < gen_id and g.outbox_status == "uncertain" for g in state.generations)


def any_prior_gen_unpublished(state: CiReactorState, gen_id: int) -> bool:
    """Return True when any earlier generation has not yet reached published outbox status."""
    return any(g.gen_id < gen_id and g.outbox_status != "published" for g in state.generations)


def advance_clock(state: CiReactorState, *, ticks: int = 1) -> CiReactorState:
    """Advance the monotonic server clock by ``ticks``."""
    if ticks < 0:
        raise ValueError("ticks must be >= 0")
    return replace(state, server_clock=state.server_clock + ticks)


def record_heartbeat(state: CiReactorState, worker_id: str) -> CiReactorState:
    """Refresh ``worker_id``'s heartbeat timestamp to the current server clock."""
    worker = get_worker(state, worker_id)
    if worker.last_heartbeat >= state.server_clock:
        return state
    updated = replace(worker, last_heartbeat=state.server_clock)
    return replace(state, workers=_replace_worker(state, updated))


def admit_trigger(state: CiReactorState, trigger: CiTrigger) -> CiReactorState:
    """Idempotently record push/PR delivery and upsert generation 1 at most once."""
    if trigger not in ("push", "pull_request"):
        raise CiReactorError(f"invalid trigger: {trigger!r}")
    if trigger == "push" and state.push_delivered:
        return state
    if trigger == "pull_request" and state.pr_delivered:
        return state

    generations = state.generations
    current_gen = state.current_gen
    if not any(g.gen_id == 1 for g in generations):
        gen1 = CiGenerationState(
            gen_id=1,
            queued_at=state.server_clock,
            external_id=external_id_for_generation(state.job_key, 1),
        )
        generations = (*generations, gen1)
        current_gen = 1 if current_gen == 0 else current_gen

    return replace(
        state,
        push_delivered=state.push_delivered or trigger == "push",
        pr_delivered=state.pr_delivered or trigger == "pull_request",
        current_gen=current_gen,
        generations=generations,
    )


def _is_verified_green(state: CiReactorState) -> bool:
    if state.current_gen < 1:
        return False
    current = get_generation(state, state.current_gen)
    return (
        current.verdict == "success"
        and current.outbox_status == "published"
        and state.gh_published_gen == state.current_gen
        and state.gh_gate_status == "success"
    )


def _ready_rerun_reason(
    *,
    current_job_key: CiJobKey,
    prior_verified_state: CiReactorState | None,
    base_ref_changed: bool | None,
    workflow_def_changed: bool | None,
    draft_had_skipped_required_jobs: bool | None,
) -> str | None:
    checks: tuple[tuple[bool, str], ...] = (
        (
            prior_verified_state is None or prior_verified_state.current_gen < 1,
            "no verified Draft CI run recorded; fresh full CI required",
        ),
        (
            prior_verified_state is not None and prior_verified_state.job_key != current_job_key,
            "job_key/head_sha changed since verified Draft CI run; fresh full CI required",
        ),
        (
            base_ref_changed is True,
            "base/merge ref changed since verified Draft CI run; fresh full CI required",
        ),
        (
            workflow_def_changed is True,
            "workflow/check definition changed since Draft CI run; fresh full CI required",
        ),
        (
            draft_had_skipped_required_jobs is True,
            "draft CI run skipped required jobs; fresh full CI required",
        ),
        (
            None in (base_ref_changed, workflow_def_changed, draft_had_skipped_required_jobs),
            "Draft CI input equivalence is unproven; fresh full CI required",
        ),
    )
    return next((msg for failed, msg in checks if failed), None)


def evaluate_pr_delivery(
    action: str,
    *,
    current_job_key: CiJobKey,
    prior_verified_state: CiReactorState | None = None,
    base_ref_changed: bool | None = None,
    workflow_def_changed: bool | None = None,
    draft_had_skipped_required_jobs: bool | None = None,
) -> CiPrDeliveryDecision:
    """Fail-closed PR admission-equivalence check built on Model 0028 `CiJobKey` (#842)."""
    if action in ADMITTED_PR_ACTIONS:
        sha8 = current_job_key.commit_sha[:8]
        return CiPrDeliveryDecision(
            admit_full_ci=True,
            run_ready_guards=True,
            reason=f"pull_request.{action} admits idempotent generation for {sha8}",
        )
    if action == "converted_to_draft":
        return CiPrDeliveryDecision(
            admit_full_ci=False,
            run_ready_guards=False,
            reason="pull_request.converted_to_draft requires neither full CI nor ready guards",
        )
    if action != "ready_for_review":
        raise CiReactorError(f"unsupported pull_request action: {action!r}")

    rerun_reason = _ready_rerun_reason(
        current_job_key=current_job_key,
        prior_verified_state=prior_verified_state,
        base_ref_changed=base_ref_changed,
        workflow_def_changed=workflow_def_changed,
        draft_had_skipped_required_jobs=draft_had_skipped_required_jobs,
    )
    if rerun_reason is not None:
        return CiPrDeliveryDecision(
            admit_full_ci=True,
            run_ready_guards=True,
            reason=rerun_reason,
        )
    return CiPrDeliveryDecision(
        admit_full_ci=False,
        run_ready_guards=True,
        reason="proven unchanged Draft CI inputs; retain current generation and run ready guards",
        verified_green=prior_verified_state is not None
        and _is_verified_green(prior_verified_state),
    )


def admit_pr_action(
    state: CiReactorState,
    action: str,
    *,
    base_ref_changed: bool | None = None,
    workflow_def_changed: bool | None = None,
    draft_had_skipped_required_jobs: bool | None = None,
) -> tuple[CiReactorState, CiPrDeliveryDecision]:
    """Apply a pull_request lifecycle action without redundant ready_for_review re-runs (#842)."""
    decision = evaluate_pr_delivery(
        action,
        current_job_key=state.job_key,
        prior_verified_state=state,
        base_ref_changed=base_ref_changed,
        workflow_def_changed=workflow_def_changed,
        draft_had_skipped_required_jobs=draft_had_skipped_required_jobs,
    )
    if not decision.admit_full_ci:
        return state, decision
    if action in ADMITTED_PR_ACTIONS or state.current_gen < 1:
        return admit_trigger(state, "pull_request"), decision
    current = get_generation(state, state.current_gen)
    if current.verdict == "none":
        raise CiReactorError(
            f"cannot reuse in-flight generation {current.gen_id}: {decision.reason}"
        )
    return admit_rerequest(state), decision


def admit_rerequest(state: CiReactorState) -> CiReactorState:
    """Create the next sequential generation after the current generation decides."""
    current = _require_current_gen(state)
    if current.verdict == "none":
        raise CiReactorError(f"cannot rerequest generation {current.gen_id} without a verdict")
    next_gen_id = state.current_gen + 1
    next_gen = CiGenerationState(
        gen_id=next_gen_id,
        queued_at=state.server_clock,
        external_id=external_id_for_generation(state.job_key, next_gen_id),
    )
    return replace(
        state,
        rerequest_count=state.rerequest_count + 1,
        current_gen=next_gen_id,
        generations=(*state.generations, next_gen),
        rerequest_pending_sent=False,
    )


def pause_worker(state: CiReactorState, worker_id: str) -> CiReactorState:
    """Pause an active worker non-destructively (draining if it holds a live lease)."""
    worker = get_worker(state, worker_id)
    if worker.availability != "active":
        raise CiReactorError(f"worker {worker_id} is {worker.availability}, not active")
    next_avail = "draining" if worker.active_lease_epoch > 0 else "paused"
    updated = replace(worker, availability=next_avail)
    return replace(state, workers=_replace_worker(state, updated))


def resume_worker(state: CiReactorState, worker_id: str) -> CiReactorState:
    """Return a draining or paused worker to active with a fresh heartbeat."""
    worker = get_worker(state, worker_id)
    if worker.availability == "active":
        raise CiReactorError(f"worker {worker_id} is already active")
    updated = replace(worker, availability="active", last_heartbeat=state.server_clock)
    return replace(state, workers=_replace_worker(state, updated))


def expire_lease(state: CiReactorState) -> CiReactorState:
    """Reclaim an expired lease and finish draining its former owner into paused."""
    gen = _require_current_gen(state)
    if gen.verdict != "none" or not lease_is_expired(gen, state.server_clock):
        raise CiReactorError(f"generation {gen.gen_id} does not have an expired active lease")
    prev_owner = _finish_worker_lease(get_worker(state, gen.lease_owner))
    cleared_gen = replace(gen, lease_owner="", lease_epoch=0, lease_expires_at=0)
    return replace(
        state,
        workers=_replace_worker(state, prev_owner),
        generations=_replace_generation(state, cleared_gen),
    )


def claim_lease(state: CiReactorState, worker_id: str) -> CiReactorState:
    """Atomically grant a fresh monotonic ``lease_epoch`` to an eligible worker."""
    gen = _require_current_gen(state)
    if not worker_eligible_for_gen(state, worker_id, gen.gen_id):
        raise CiReactorError(f"worker {worker_id} is not eligible to claim gen {gen.gen_id}")

    workers = state.workers
    if gen.lease_owner and gen.lease_owner != worker_id:
        prev_owner = _finish_worker_lease(get_worker(state, gen.lease_owner))
        workers = tuple(prev_owner if w.worker_id == prev_owner.worker_id else w for w in workers)

    epoch = state.next_lease_epoch
    worker = replace(get_worker(state, worker_id), active_lease_epoch=epoch)
    workers = tuple(worker if w.worker_id == worker_id else w for w in workers)
    leased_gen = replace(
        gen,
        lease_owner=worker_id,
        lease_epoch=epoch,
        lease_expires_at=state.server_clock + state.policy.lease_ttl_ticks,
    )
    return replace(
        state,
        workers=workers,
        generations=_replace_generation(state, leased_gen),
        next_lease_epoch=epoch + 1,
        max_epoch_seen=epoch,
    )


def submit_test_verdict(
    state: CiReactorState,
    worker_id: str,
    lease_epoch: int,
    outcome: CiTestOutcome,
) -> CiReactorState:
    """Commit a terminal test verdict under live lease-epoch fencing and queue publish."""
    if outcome not in ("success", "failure"):
        raise CiReactorError(f"invalid test outcome: {outcome!r}")
    gen, worker = _require_live_lease(state, worker_id, lease_epoch)
    decided_gen = replace(
        gen,
        verdict=outcome,
        lease_owner="",
        lease_epoch=0,
        lease_expires_at=0,
        outbox_status="pending",
    )
    return replace(
        state,
        workers=_replace_worker(state, _finish_worker_lease(worker)),
        generations=_replace_generation(state, decided_gen),
    )


def submit_infra_failure(
    state: CiReactorState,
    worker_id: str,
    lease_epoch: int,
) -> CiReactorState:
    """Record a fenced infra failure; exhaustion commits terminal ``infra_error``."""
    gen, worker = _require_live_lease(state, worker_id, lease_epoch)
    exhausted = gen.infra_retries >= state.policy.max_infra_retries
    updated_gen = replace(
        gen,
        infra_retries=gen.infra_retries if exhausted else gen.infra_retries + 1,
        infra_exhausted=exhausted,
        verdict="infra_error" if exhausted else "none",
        outbox_status="pending" if exhausted else gen.outbox_status,
        lease_owner="",
        lease_epoch=0,
        lease_expires_at=0,
    )
    return replace(
        state,
        workers=_replace_worker(state, _finish_worker_lease(worker)),
        generations=_replace_generation(state, updated_gen),
    )


def publish_rerequest_pending(state: CiReactorState) -> CiReactorState:
    """Transition the external gate to ``pending`` once a rerequest generation starts."""
    if not state.policy.pending_rerequest_blocks:
        raise CiReactorError("pending rerequest blocking is disabled by pool policy")
    gen = _require_current_gen(state)
    if state.current_gen < _FIRST_REREQUEST_GEN or gen.verdict != "none":
        raise CiReactorError("rerequest pending requires an undecided generation >= 2")
    if state.rerequest_pending_sent:
        raise CiReactorError("rerequest pending already sent for current generation")
    if any_prior_gen_uncertain(state, state.current_gen):
        raise CiReactorError("cannot publish pending while a prior generation is uncertain")
    return replace(state, gh_gate_status="pending", rerequest_pending_sent=True)


def _require_ready_to_publish(
    state: CiReactorState,
    gen_id: int,
    *,
    external_run_exists: bool,
) -> CiGenerationState:
    gen = get_generation(state, gen_id)
    if gen.outbox_status != "pending":
        raise CiReactorError(f"generation {gen_id} outbox_status is {gen.outbox_status}")
    if any_prior_gen_unpublished(state, gen_id):
        raise CiReactorError(f"cannot publish generation {gen_id} while prior gen is unpublished")
    if external_run_exists:
        raise CiReactorError(f"external Check Run already exists for {gen.external_id}")
    return gen


def record_publish_ok(
    state: CiReactorState,
    gen_id: int,
    *,
    external_run_exists: bool,
) -> CiReactorState:
    """Record a clean Check Run creation in strict generation order."""
    gen = _require_ready_to_publish(state, gen_id, external_run_exists=external_run_exists)
    return _apply_published_generation(state, gen)


def record_publish_uncertain(
    state: CiReactorState,
    gen_id: int,
    *,
    external_run_exists: bool,
) -> CiReactorState:
    """Mark a publish intent ``uncertain`` when its create response is lost."""
    gen = _require_ready_to_publish(state, gen_id, external_run_exists=external_run_exists)
    updated_gen = replace(gen, outbox_status="uncertain")
    return replace(state, generations=_replace_generation(state, updated_gen))


def reconcile_uncertain_publish(
    state: CiReactorState,
    gen_id: int,
    *,
    external_run_exists: bool,
) -> CiReactorState:
    """Reconcile an uncertain publish intent via ``external_id`` lookup without duplication."""
    gen = get_generation(state, gen_id)
    if gen.outbox_status != "uncertain":
        raise CiReactorError(
            f"generation {gen_id} outbox_status is {gen.outbox_status}, not uncertain"
        )
    if external_run_exists:
        return _apply_published_generation(state, gen)
    return replace(
        state, generations=_replace_generation(state, replace(gen, outbox_status="pending"))
    )
