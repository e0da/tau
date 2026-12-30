"""Behavioral Quint ITF trace-replay driver binding Model 0028 to fleet_ci.py (#788)."""

from __future__ import annotations

import subprocess
import tempfile
from dataclasses import replace
from pathlib import Path
from typing import Any, Literal, cast

import pytest

from tau.contracts.fleet_ci import (
    CiJobKey,
    CiLeaseConflictError,
    CiReactorError,
    CiReactorPolicy,
    CiReactorState,
    CiWorkerAvailability,
    CiWorkerState,
)
from tau.domain.fleet_ci import (
    admit_pr_action,
    admit_rerequest,
    admit_trigger,
    advance_clock,
    claim_lease,
    expire_lease,
    external_id_for_generation,
    init_reactor,
    pause_worker,
    publish_rerequest_pending,
    reconcile_uncertain_publish,
    record_heartbeat,
    record_publish_ok,
    record_publish_uncertain,
    resume_worker,
    submit_infra_failure,
    submit_test_verdict,
    worker_eligible_for_gen,
)
from tau.testing.itf_replay import ItfTrace, load_itf_trace, run_quint_itf

REPO_ROOT = Path(__file__).resolve().parents[2]
MODEL_FILE = REPO_ROOT / "models" / "fleet_ci_reactor" / "fleet_ci_reactor.qnt"
QUINT_WARMUP_SPECS = (MODEL_FILE,)

W1 = "ci_worker.tier1_primary"
W2 = "ci_worker.tier2_fallback"
ALL_WORKERS = (W1, W2)
GRACE_WINDOW = 2
HEARTBEAT_TTL = 2
LEASE_TTL = 2
MAX_INFRA_RETRIES = 2

JOB_KEY = CiJobKey(
    repository_id="org/model-0028",
    commit_sha="b" * 40,
    check_name="ci/fleet",
)
POLICY = CiReactorPolicy(
    priority_grace_ticks=GRACE_WINDOW,
    heartbeat_ttl_ticks=HEARTBEAT_TTL,
    lease_ttl_ticks=LEASE_TTL,
    max_infra_retries=MAX_INFRA_RETRIES,
    pending_rerequest_blocks=True,
)


def _int_keyed(raw: dict[Any, Any]) -> dict[int, Any]:
    return {int(k): v for k, v in raw.items()}


def _model_is_fresh(worker: dict[str, Any], now: int) -> bool:
    return (now - int(worker["last_heartbeat"])) <= HEARTBEAT_TTL


def _model_higher_tier_active_fresh(
    workers: dict[str, dict[str, Any]],
    wid: str,
    now: int,
) -> bool:
    my_prio = int(workers[wid]["priority"])
    return any(
        int(w["priority"]) < my_prio
        and str(w["availability"]) == "active"
        and _model_is_fresh(w, now)
        for w in workers.values()
    )


def _model_worker_eligible(
    workers: dict[str, dict[str, Any]],
    wid: str,
    gen: dict[str, Any],
    now: int,
) -> bool:
    w = workers[wid]
    lease_owner = str(gen["lease_owner"])
    expired = lease_owner != "" and now >= int(gen["lease_expires_at"])
    return (
        str(w["availability"]) == "active"
        and _model_is_fresh(w, now)
        and int(w["active_lease_epoch"]) == 0
        and str(gen["verdict"]) == "none"
        and (lease_owner == "" or expired)
        and (
            not _model_higher_tier_active_fresh(workers, wid, now)
            or now >= int(gen["queued_at"]) + GRACE_WINDOW
        )
    )


def _init_from_model(state: dict[str, Any]) -> CiReactorState:
    raw_workers = cast(dict[str, dict[str, Any]], state["workers"])
    workers = tuple(
        CiWorkerState(
            worker_id=wid,
            priority=int(raw_workers[wid]["priority"]),
            availability=cast(CiWorkerAvailability, str(raw_workers[wid]["availability"])),
            last_heartbeat=int(raw_workers[wid]["last_heartbeat"]),
            active_lease_epoch=int(raw_workers[wid]["active_lease_epoch"]),
        )
        for wid in sorted(raw_workers)
    )
    return init_reactor(JOB_KEY, POLICY, workers)


def _assert_state_parity(py: CiReactorState, model: dict[str, Any], step_idx: int) -> None:
    assert py.server_clock == int(model["server_clock"]), f"step {step_idx}: server_clock"
    assert py.push_delivered is bool(model["push_delivered"]), f"step {step_idx}: push_delivered"
    assert py.pr_delivered is bool(model["pr_delivered"]), f"step {step_idx}: pr_delivered"
    assert py.rerequest_count == int(model["rerequest_count"]), f"step {step_idx}: rerequest_count"
    assert py.current_gen == int(model["current_gen"]), f"step {step_idx}: current_gen"
    assert py.next_lease_epoch == int(model["next_lease_epoch"]), (
        f"step {step_idx}: next_lease_epoch"
    )
    assert py.max_epoch_seen == int(model["max_epoch_seen"]), f"step {step_idx}: max_epoch_seen"
    assert list(py.gh_publish_order) == [int(g) for g in model["gh_publish_order"]], (
        f"step {step_idx}: gh_publish_order"
    )
    assert py.gh_published_gen == int(model["gh_published_gen"]), (
        f"step {step_idx}: gh_published_gen"
    )
    assert py.gh_gate_status == str(model["gh_gate_status"]), f"step {step_idx}: gh_gate_status"
    assert py.rerequest_pending_sent is bool(model["rerequest_pending_sent"]), (
        f"step {step_idx}: rerequest_pending_sent"
    )

    m_workers = cast(dict[str, dict[str, Any]], model["workers"])
    assert {w.worker_id for w in py.workers} == set(m_workers)
    for w in py.workers:
        mw = m_workers[w.worker_id]
        assert w.priority == int(mw["priority"]), f"step {step_idx}: {w.worker_id}.priority"
        assert w.availability == str(mw["availability"]), (
            f"step {step_idx}: {w.worker_id}.availability"
        )
        assert w.last_heartbeat == int(mw["last_heartbeat"]), (
            f"step {step_idx}: {w.worker_id}.last_heartbeat"
        )
        assert w.active_lease_epoch == int(mw["active_lease_epoch"]), (
            f"step {step_idx}: {w.worker_id}.active_lease_epoch"
        )

    m_gens = _int_keyed(cast(dict[Any, Any], model["generations"]))
    assert {g.gen_id for g in py.generations} == set(m_gens), f"step {step_idx}: gen keys"
    for g in py.generations:
        mg = m_gens[g.gen_id]
        assert g.queued_at == int(mg["queued_at"]), f"step {step_idx}: gen {g.gen_id}.queued_at"
        assert g.verdict == str(mg["verdict"]), f"step {step_idx}: gen {g.gen_id}.verdict"
        assert g.infra_retries == int(mg["infra_retries"]), (
            f"step {step_idx}: gen {g.gen_id}.infra_retries"
        )
        assert g.infra_exhausted is bool(mg["infra_exhausted"]), (
            f"step {step_idx}: gen {g.gen_id}.infra_exhausted"
        )
        assert g.lease_owner == str(mg["lease_owner"]), (
            f"step {step_idx}: gen {g.gen_id}.lease_owner"
        )
        assert g.lease_epoch == int(mg["lease_epoch"]), (
            f"step {step_idx}: gen {g.gen_id}.lease_epoch"
        )
        assert g.lease_expires_at == int(mg["lease_expires_at"]), (
            f"step {step_idx}: gen {g.gen_id}.lease_expires_at"
        )
        assert g.outbox_status == str(mg["outbox_status"]), (
            f"step {step_idx}: gen {g.gen_id}.outbox_status"
        )
        assert g.external_id == external_id_for_generation(py.job_key, g.gen_id), (
            f"step {step_idx}: gen {g.gen_id}.external_id"
        )

    if py.current_gen >= 1:
        cg = m_gens[py.current_gen]
        for wid in ALL_WORKERS:
            expected = _model_worker_eligible(m_workers, wid, cg, py.server_clock)
            assert worker_eligible_for_gen(py, wid, py.current_gen) is expected, (
                f"step {step_idx}: eligibility mismatch for {wid}"
            )


def _assert_invariants(py: CiReactorState, model: dict[str, Any], step_idx: int) -> None:
    if py.rerequest_count == 0:
        assert py.current_gen <= 1 and len(py.generations) <= 1, f"step {step_idx}: I1"
    for w in py.workers:
        if w.availability == "paused":
            assert w.active_lease_epoch == 0, f"step {step_idx}: I3 worker epoch"
            assert all(g.lease_owner != w.worker_id for g in py.generations), (
                f"step {step_idx}: I3 paused holds lease"
            )
    assert py.next_lease_epoch == py.max_epoch_seen + 1, f"step {step_idx}: I4 monotonic epoch"
    assert list(py.gh_publish_order) == sorted(set(py.gh_publish_order)), (
        f"step {step_idx}: I5 publish order"
    )
    create_counts = _int_keyed(cast(dict[Any, Any], model["gh_create_counts"]))
    assert all(int(c) <= 1 for c in create_counts.values()), f"step {step_idx}: I5 duplicate create"
    for g in py.generations:
        assert g.infra_retries <= py.policy.max_infra_retries, f"step {step_idx}: I6 max retries"
        if g.infra_exhausted:
            assert g.verdict == "infra_error", f"step {step_idx}: I6 infra_exhausted verdict"
    if py.current_gen >= 2 and py.rerequest_pending_sent:
        cg = next(g for g in py.generations if g.gen_id == py.current_gen)
        if cg.verdict == "none":
            assert py.gh_gate_status == "pending", f"step {step_idx}: I7 stale green"


def _step_publish_transition(
    py: CiReactorState,
    prev: dict[str, Any],
    curr: dict[str, Any],
    stats: dict[str, int],
) -> CiReactorState | None:
    prev_gens = _int_keyed(cast(dict[Any, Any], prev["generations"]))
    curr_gens = _int_keyed(cast(dict[Any, Any], curr["generations"]))
    prev_runs = _int_keyed(cast(dict[Any, Any], prev["gh_runs_by_ext_id"]))
    for gen_id in sorted(prev_gens):
        p_out = str(prev_gens[gen_id]["outbox_status"])
        c_out = str(curr_gens[gen_id]["outbox_status"])
        if p_out == c_out:
            continue
        ext_id = int(prev_gens[gen_id]["external_id"])
        exists = ext_id in prev_runs
        if p_out == "pending" and c_out == "published":
            stats["publish_ok"] += 1
            return record_publish_ok(py, gen_id, external_run_exists=exists)
        if p_out == "pending" and c_out == "uncertain":
            stats["publish_uncertain"] += 1
            return record_publish_uncertain(py, gen_id, external_run_exists=exists)
        if p_out == "uncertain" and c_out in ("published", "pending"):
            stats["reconciled"] += 1
            return reconcile_uncertain_publish(py, gen_id, external_run_exists=exists)
    return None


def _step_stale_rejection(
    py: CiReactorState,
    prev: dict[str, Any],
    stats: dict[str, int],
) -> CiReactorState:
    stats["stale_rejections"] += 1
    cg = _int_keyed(cast(dict[Any, Any], prev["generations"]))[int(prev["current_gen"])]
    now = int(prev["server_clock"])
    fenced_count = 0
    for wid in ALL_WORKERS:
        for epoch in range(1, int(prev["max_epoch_seen"]) + 1):
            is_live = (
                str(cg["lease_owner"]) == wid
                and int(cg["lease_epoch"]) == epoch
                and now < int(cg["lease_expires_at"])
                and str(cg["verdict"]) == "none"
            )
            if is_live:
                continue
            fenced_count += 1
            with pytest.raises(CiLeaseConflictError):
                submit_test_verdict(py, wid, epoch, "success")
            with pytest.raises(CiLeaseConflictError):
                submit_infra_failure(py, wid, epoch)
    assert fenced_count >= 1
    return py


def _try_top_level_step(
    py: CiReactorState,
    prev: dict[str, Any],
    curr: dict[str, Any],
    stats: dict[str, int],
) -> CiReactorState | None:
    updated: CiReactorState | None = None
    if int(curr["server_clock"]) > int(prev["server_clock"]):
        updated = advance_clock(py, ticks=int(curr["server_clock"]) - int(prev["server_clock"]))
    elif not bool(prev["push_delivered"]) and bool(curr["push_delivered"]):
        stats["admissions"] += 1
        updated = admit_trigger(py, "push")
    elif not bool(prev["pr_delivered"]) and bool(curr["pr_delivered"]):
        stats["admissions"] += 1
        updated = admit_trigger(py, "pull_request")
    elif not bool(prev["ready_for_review_delivered"]) and bool(curr["ready_for_review_delivered"]):
        stats["ready_for_review_reused"] += 1
        updated, decision = admit_pr_action(
            py,
            "ready_for_review",
            base_ref_changed=False,
            workflow_def_changed=False,
            draft_had_skipped_required_jobs=False,
        )
        assert decision.verified_green is (
            updated.gh_published_gen == updated.current_gen and updated.gh_gate_status == "success"
        )
        assert decision.admit_full_ci is False
        assert decision.run_ready_guards is True
    elif int(curr["rerequest_count"]) > int(prev["rerequest_count"]):
        stats["rerequests"] += 1
        updated = admit_rerequest(py)
    return updated


def _try_fence_or_claim_step(
    py: CiReactorState,
    prev: dict[str, Any],
    curr: dict[str, Any],
    stats: dict[str, int],
) -> CiReactorState | None:
    if int(curr["stale_rejections"]) > int(prev["stale_rejections"]):
        return _step_stale_rejection(py, prev, stats)
    if not bool(prev["rerequest_pending_sent"]) and bool(curr["rerequest_pending_sent"]):
        stats["rerequest_pending"] += 1
        return publish_rerequest_pending(py)
    if int(curr["max_epoch_seen"]) > int(prev["max_epoch_seen"]):
        stats["claims"] += 1
        cg = _int_keyed(cast(dict[Any, Any], curr["generations"]))[int(curr["current_gen"])]
        return claim_lease(py, str(cg["lease_owner"]))
    return _step_publish_transition(py, prev, curr, stats)


def _try_gen_step(
    py: CiReactorState,
    prev: dict[str, Any],
    curr: dict[str, Any],
    stats: dict[str, int],
) -> CiReactorState | None:
    prev_gens = _int_keyed(cast(dict[Any, Any], prev["generations"]))
    curr_gens = _int_keyed(cast(dict[Any, Any], curr["generations"]))
    cg_id = int(curr["current_gen"])
    if cg_id < 1 or cg_id not in prev_gens:
        return None
    pg, cg = prev_gens[cg_id], curr_gens[cg_id]
    updated: CiReactorState | None = None
    if str(pg["verdict"]) != str(cg["verdict"]):
        owner, epoch = str(pg["lease_owner"]), int(pg["lease_epoch"])
        if str(cg["verdict"]) == "infra_error":
            stats["infra_exhausted"] += 1
            updated = submit_infra_failure(py, owner, epoch)
        else:
            stats["verdicts"] += 1
            updated = submit_test_verdict(
                py, owner, epoch, cast(Literal["success", "failure"], str(cg["verdict"]))
            )
    elif int(cg["infra_retries"]) > int(pg["infra_retries"]):
        stats["infra_retries"] += 1
        updated = submit_infra_failure(py, str(pg["lease_owner"]), int(pg["lease_epoch"]))
    elif str(pg["lease_owner"]) != "" and str(cg["lease_owner"]) == "":
        stats["expiries"] += 1
        updated = expire_lease(py)
    return updated


def _try_worker_step(
    py: CiReactorState,
    prev: dict[str, Any],
    curr: dict[str, Any],
    stats: dict[str, int],
) -> CiReactorState | None:
    prev_workers = cast(dict[str, dict[str, Any]], prev["workers"])
    curr_workers = cast(dict[str, dict[str, Any]], curr["workers"])
    for wid in ALL_WORKERS:
        pw, cw = prev_workers[wid], curr_workers[wid]
        if str(pw["availability"]) == "active" and str(cw["availability"]) != "active":
            stats["pauses"] += 1
            return pause_worker(py, wid)
        if str(pw["availability"]) != "active" and str(cw["availability"]) == "active":
            stats["resumes"] += 1
            return resume_worker(py, wid)
        if int(cw["last_heartbeat"]) > int(pw["last_heartbeat"]):
            stats["heartbeats"] += 1
            return record_heartbeat(py, wid)
    return None


def _apply_model_step(
    py: CiReactorState,
    prev: dict[str, Any],
    curr: dict[str, Any],
    stats: dict[str, int],
) -> CiReactorState:
    for handler in (_try_top_level_step, _try_fence_or_claim_step, _try_gen_step, _try_worker_step):
        updated = handler(py, prev, curr, stats)
        if updated is not None:
            return updated
    return py


def _new_replay_stats() -> dict[str, int]:
    return {
        "states": 0,
        "admissions": 0,
        "ready_for_review_reused": 0,
        "rerequests": 0,
        "rerequest_pending": 0,
        "claims": 0,
        "verdicts": 0,
        "infra_retries": 0,
        "infra_exhausted": 0,
        "expiries": 0,
        "pauses": 0,
        "resumes": 0,
        "heartbeats": 0,
        "stale_rejections": 0,
        "publish_ok": 0,
        "publish_uncertain": 0,
        "reconciled": 0,
    }


def _replay_prefix(
    states: tuple[dict[str, Any], ...],
) -> tuple[CiReactorState, dict[str, int]]:
    stats = _new_replay_stats()
    py = _init_from_model(states[0])
    _assert_state_parity(py, states[0], 0)
    _assert_invariants(py, states[0], 0)
    stats["states"] = 1

    for idx in range(1, len(states)):
        py = _apply_model_step(py, states[idx - 1], states[idx], stats)
        _assert_state_parity(py, states[idx], idx)
        _assert_invariants(py, states[idx], idx)
        stats["states"] += 1

    return py, stats


def replay_fleet_ci_trace(states: tuple[dict[str, Any], ...]) -> dict[str, int]:
    """Replay every state and transition of a Model 0028 ITF trace against fleet_ci.py."""
    _, stats = _replay_prefix(states)
    return stats


def _run_quint_witness_itf(invariant_expr: str, *, seed: int = 0x28) -> ItfTrace:
    with tempfile.TemporaryDirectory(prefix="tau-0028-itf-") as tmpdir:
        out_path = Path(tmpdir) / "witness.itf.json"
        cmd = [
            "quint",
            "run",
            "--backend=rust",
            f"--out-itf={out_path}",
            "--max-samples=2000",
            "--max-steps=45",
            f"--seed={seed}",
            f"--invariant={invariant_expr}",
            str(MODEL_FILE),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        assert proc.returncode != 0 and out_path.is_file(), (
            f"expected Quint witness trace for {invariant_expr!r}, exit={proc.returncode}\n"
            f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
        )
        return load_itf_trace(out_path)


@pytest.mark.parametrize("seed", [3, 7, 11, 19, 29])
def test_fleet_ci_reactor_seeded_itf_replay(seed: int) -> None:
    trace = run_quint_itf(MODEL_FILE, max_samples=1, max_steps=60, seed=seed)
    assert len(trace.states) > 1
    stats = replay_fleet_ci_trace(trace.states)
    assert stats["states"] == len(trace.states)


@pytest.mark.parametrize(
    ("scenario_id", "witness_invariant", "required_stat"),
    [
        (
            "dedup_push_and_pr",
            "not(push_delivered and pr_delivered and rerequest_count == 0 and current_gen == 1)",
            "admissions",
        ),
        (
            "rerequest_pending_gate",
            'not(current_gen == 2 and rerequest_pending_sent and gh_gate_status == "pending")',
            "rerequest_pending",
        ),
        (
            "pause_drain_clean_exit",
            (
                'not(current_gen >= 1 and drained_cleanly.contains("ci_worker.tier1_primary") '
                'and workers.get("ci_worker.tier1_primary").availability == "paused" '
                'and workers.get("ci_worker.tier1_primary").active_lease_epoch == 0 '
                'and generations.get(1).verdict != "none")'
            ),
            "pauses",
        ),
        (
            "tier2_claim_after_grace_window",
            "not(claim_history.exists(c => c.higher_tier_active_fresh_at_claim))",
            "claims",
        ),
        (
            "stale_epoch_fenced_409",
            "not(max_epoch_seen >= 2 and stale_rejections >= 1)",
            "stale_rejections",
        ),
        (
            "uncertain_publish_reconciled",
            (
                "not(uncertain_reconciled_count >= 1 and generations.keys().contains(1) "
                'and generations.get(1).outbox_status == "published")'
            ),
            "reconciled",
        ),
        (
            "infra_retry_exhaustion",
            (
                "not(generations.keys().contains(1) and generations.get(1).infra_exhausted "
                'and generations.get(1).verdict == "infra_error")'
            ),
            "infra_exhausted",
        ),
        (
            "ready_for_review_reuses_verified_gen1",
            (
                "not(pr_delivered and ready_for_review_delivered and rerequest_count == 0 "
                'and current_gen == 1 and gh_gate_status == "success")'
            ),
            "ready_for_review_reused",
        ),
    ],
)
def test_fleet_ci_reactor_witness_itf_replay(
    scenario_id: str,
    witness_invariant: str,
    required_stat: str,
) -> None:
    trace = _run_quint_witness_itf(witness_invariant)
    stats = replay_fleet_ci_trace(trace.states)
    assert stats[required_stat] >= 1, f"[{scenario_id}] expected {required_stat} >= 1, got {stats}"


def test_fleet_ci_reactor_itf_replay_fails_loudly_on_mutated_grace_violation() -> None:
    trace = _run_quint_witness_itf(
        "not(claim_history.exists(c => c.higher_tier_active_fresh_at_claim))"
    )
    target_idx: int | None = None
    for idx in range(len(trace.states) - 1):
        prev, curr = trace.states[idx], trace.states[idx + 1]
        if int(curr["max_epoch_seen"]) <= int(prev["max_epoch_seen"]):
            continue
        cg_id = int(curr["current_gen"])
        cg = _int_keyed(cast(dict[Any, Any], curr["generations"]))[cg_id]
        if str(cg["lease_owner"]) == W2 and _model_higher_tier_active_fresh(
            cast(dict[str, dict[str, Any]], prev["workers"]),
            W2,
            int(prev["server_clock"]),
        ):
            target_idx = idx
            break
    assert target_idx is not None
    prev_model, curr_model = trace.states[target_idx], trace.states[target_idx + 1]
    py_before, stats_ok = _replay_prefix(trace.states[: target_idx + 1])
    assert _apply_model_step(py_before, prev_model, curr_model, stats_ok).current_gen >= 1

    # Advance queued_at to server_clock so only the grace-window guard blocks the Tier-2 claim.
    premature_py = replace(
        py_before,
        generations=tuple(
            replace(g, queued_at=py_before.server_clock) if g.gen_id == py_before.current_gen else g
            for g in py_before.generations
        ),
    )
    with pytest.raises(CiReactorError, match="not eligible"):
        _apply_model_step(premature_py, prev_model, curr_model, _new_replay_stats())
