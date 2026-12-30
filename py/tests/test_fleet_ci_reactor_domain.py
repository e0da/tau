"""Unit tests for the pure Model 0028 Fleet CI Reactor domain engine (#788)."""

from __future__ import annotations

import pytest

from tau.contracts.fleet_ci import (
    CiJobKey,
    CiLeaseConflictError,
    CiReactorError,
    CiReactorPolicy,
    CiReactorState,
    CiWorkerState,
)
from tau.domain.fleet_ci import (
    admit_pr_action,
    admit_rerequest,
    admit_trigger,
    advance_clock,
    any_prior_gen_uncertain,
    any_prior_gen_unpublished,
    claim_lease,
    evaluate_pr_delivery,
    expire_lease,
    external_id_for_generation,
    get_generation,
    get_worker,
    higher_tier_active_and_fresh,
    init_reactor,
    is_worker_fresh,
    lease_is_expired,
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

W1 = "ci_worker.tier1_primary"
W2 = "ci_worker.tier2_fallback"
SHA = "a" * 40


def _make_state(
    *,
    pending_rerequest_blocks: bool = True,
) -> CiReactorState:
    job_key = CiJobKey(repository_id="org/private-repo", commit_sha=SHA, check_name="ci/verify")
    policy = CiReactorPolicy(
        priority_grace_ticks=2,
        heartbeat_ttl_ticks=2,
        lease_ttl_ticks=2,
        max_infra_retries=2,
        pending_rerequest_blocks=pending_rerequest_blocks,
    )
    workers = (
        CiWorkerState(worker_id=W1, priority=1),
        CiWorkerState(worker_id=W2, priority=2),
    )
    return init_reactor(job_key, policy, workers)


def test_validation_rejects_invalid_job_key_policy_and_workers() -> None:
    with pytest.raises(ValueError, match="repository_id"):
        CiJobKey(repository_id="", commit_sha=SHA, check_name="ci/verify")
    with pytest.raises(ValueError, match="commit_sha"):
        CiJobKey(repository_id="org/repo", commit_sha="not-a-sha", check_name="ci/verify")
    with pytest.raises(ValueError, match="check_name"):
        CiJobKey(repository_id="org/repo", commit_sha=SHA, check_name="")
    with pytest.raises(ValueError, match="priority_grace_ticks"):
        CiReactorPolicy(
            priority_grace_ticks=0,
            heartbeat_ttl_ticks=2,
            lease_ttl_ticks=2,
            max_infra_retries=2,
        )
    key = CiJobKey(repository_id="org/repo", commit_sha=SHA, check_name="ci/verify")
    policy = CiReactorPolicy(
        priority_grace_ticks=2,
        heartbeat_ttl_ticks=2,
        lease_ttl_ticks=2,
        max_infra_retries=2,
    )
    with pytest.raises(ValueError, match="at least one worker"):
        init_reactor(key, policy, ())
    with pytest.raises(ValueError, match="duplicate worker_id"):
        init_reactor(key, policy, (CiWorkerState(W1, 1), CiWorkerState(W1, 2)))
    with pytest.raises(ValueError, match="priority"):
        init_reactor(key, policy, (CiWorkerState(W1, 0),))


def test_dedup_push_and_pr_create_single_initial_generation() -> None:
    s0 = _make_state()
    s1 = admit_trigger(s0, "push")
    s2 = admit_trigger(s1, "pull_request")
    s3 = admit_trigger(s2, "push")

    assert s2.push_delivered is True
    assert s2.pr_delivered is True
    assert s2.current_gen == 1
    assert len(s2.generations) == 1
    assert s2.rerequest_count == 0
    assert s3 == s2
    assert get_generation(s2, 1).external_id == external_id_for_generation(s2.job_key, 1)


def test_rerequest_creates_sequential_gen_and_blocks_stale_green() -> None:
    s = admit_trigger(_make_state(), "push")
    with pytest.raises(CiReactorError, match="verdict"):
        admit_rerequest(s)

    s = claim_lease(s, W1)
    s = submit_test_verdict(s, W1, 1, "success")
    s = record_publish_ok(s, 1, external_run_exists=False)
    assert s.gh_gate_status == "success"

    s = admit_rerequest(s)
    assert s.current_gen == 2
    assert s.rerequest_count == 1
    assert s.rerequest_pending_sent is False

    s = publish_rerequest_pending(s)
    assert s.gh_gate_status == "pending"
    assert s.rerequest_pending_sent is True
    with pytest.raises(CiReactorError, match="already sent"):
        publish_rerequest_pending(s)


def test_rerequest_pending_respects_policy_flag_and_prior_uncertainty() -> None:
    disabled = _make_state(pending_rerequest_blocks=False)
    disabled = admit_trigger(disabled, "push")
    disabled = claim_lease(disabled, W1)
    disabled = submit_test_verdict(disabled, W1, 1, "success")
    disabled = admit_rerequest(disabled)
    with pytest.raises(CiReactorError, match="disabled"):
        publish_rerequest_pending(disabled)

    uncertain = admit_trigger(_make_state(), "push")
    uncertain = claim_lease(uncertain, W1)
    uncertain = submit_test_verdict(uncertain, W1, 1, "success")
    uncertain = record_publish_uncertain(uncertain, 1, external_run_exists=False)
    uncertain = admit_rerequest(uncertain)
    assert any_prior_gen_uncertain(uncertain, 2) is True
    with pytest.raises(CiReactorError, match="uncertain"):
        publish_rerequest_pending(uncertain)


def test_priority_grace_window_and_heartbeat_freshness() -> None:
    s = admit_trigger(_make_state(), "push")
    assert is_worker_fresh(get_worker(s, W1), s.server_clock, 2) is True
    assert higher_tier_active_and_fresh(s, W2) is True
    assert worker_eligible_for_gen(s, W2, 1) is False
    with pytest.raises(CiReactorError, match="not eligible"):
        claim_lease(s, W2)

    s = advance_clock(s, ticks=1)
    s = record_heartbeat(s, W1)
    s = record_heartbeat(s, W1)
    assert worker_eligible_for_gen(s, W2, 1) is False

    s = advance_clock(s, ticks=1)
    assert s.server_clock == 2
    assert worker_eligible_for_gen(s, W2, 1) is True
    s = claim_lease(s, W2)
    assert get_generation(s, 1).lease_owner == W2
    assert get_generation(s, 1).lease_epoch == 1


def test_tier2_claims_immediately_when_tier1_stale_or_paused() -> None:
    paused = admit_trigger(_make_state(), "push")
    paused = pause_worker(paused, W1)
    assert get_worker(paused, W1).availability == "paused"
    paused = claim_lease(paused, W2)
    assert get_generation(paused, 1).lease_owner == W2

    with pytest.raises(CiReactorError, match="active"):
        pause_worker(paused, W1)
    resumed = resume_worker(paused, W1)
    assert get_worker(resumed, W1).availability == "active"

    stale = admit_trigger(_make_state(), "push")
    stale = advance_clock(stale, ticks=3)
    assert is_worker_fresh(get_worker(stale, W1), stale.server_clock, 2) is False
    assert worker_eligible_for_gen(stale, W2, 1) is False
    stale = record_heartbeat(stale, W2)
    assert worker_eligible_for_gen(stale, W2, 1) is True


def test_pause_drains_live_lease_and_finishes_into_paused() -> None:
    s = admit_trigger(_make_state(), "push")
    s = claim_lease(s, W1)
    s = pause_worker(s, W1)

    w1 = get_worker(s, W1)
    g1 = get_generation(s, 1)
    assert w1.availability == "draining"
    assert w1.active_lease_epoch == 1
    assert g1.lease_owner == W1

    s = submit_test_verdict(s, W1, 1, "failure")
    assert get_worker(s, W1).availability == "paused"
    assert get_worker(s, W1).active_lease_epoch == 0
    assert get_generation(s, 1).verdict == "failure"


def test_lease_expiry_reclaim_and_stale_epoch_fencing() -> None:
    s = admit_trigger(_make_state(), "push")
    s = claim_lease(s, W1)
    s = pause_worker(s, W1)
    s = advance_clock(s, ticks=2)
    assert lease_is_expired(get_generation(s, 1), s.server_clock) is True

    with pytest.raises(CiLeaseConflictError, match="expired"):
        submit_test_verdict(s, W1, 1, "success")

    s = record_heartbeat(s, W2)
    s = claim_lease(s, W2)
    assert get_worker(s, W1).availability == "paused"
    assert get_worker(s, W1).active_lease_epoch == 0
    assert get_generation(s, 1).lease_epoch == 2
    assert s.next_lease_epoch == 3
    assert s.max_epoch_seen == 2

    with pytest.raises(CiLeaseConflictError, match="lease"):
        submit_test_verdict(s, W1, 1, "success")
    with pytest.raises(CiLeaseConflictError, match="lease"):
        submit_infra_failure(s, W1, 1)

    s_exp = admit_trigger(_make_state(), "push")
    s_exp = claim_lease(s_exp, W1)
    s_exp = pause_worker(s_exp, W1)
    s_exp = advance_clock(s_exp, ticks=2)
    s_exp = expire_lease(s_exp)
    assert get_worker(s_exp, W1).availability == "paused"
    assert get_generation(s_exp, 1).lease_owner == ""


def test_infra_retry_exhaustion_commits_infra_error_never_success() -> None:
    s = admit_trigger(_make_state(), "push")
    for expected_retries in (1, 2):
        s = claim_lease(s, W1)
        epoch = get_generation(s, 1).lease_epoch
        s = submit_infra_failure(s, W1, epoch)
        g = get_generation(s, 1)
        assert g.infra_retries == expected_retries
        assert g.infra_exhausted is False
        assert g.verdict == "none"

    s = claim_lease(s, W1)
    s = submit_infra_failure(s, W1, get_generation(s, 1).lease_epoch)
    g = get_generation(s, 1)
    assert g.infra_retries == 2
    assert g.infra_exhausted is True
    assert g.verdict == "infra_error"
    assert g.outbox_status == "pending"


def test_uncertain_publish_reconciliation_and_generation_ordering() -> None:
    s = admit_trigger(_make_state(), "push")
    s = claim_lease(s, W1)
    s = submit_test_verdict(s, W1, 1, "success")
    s = record_publish_uncertain(s, 1, external_run_exists=False)
    s = admit_rerequest(s)
    s = claim_lease(s, W1)
    s = submit_test_verdict(s, W1, 2, "failure")

    assert any_prior_gen_unpublished(s, 2) is True
    with pytest.raises(CiReactorError, match="unpublished"):
        record_publish_ok(s, 2, external_run_exists=False)
    with pytest.raises(CiReactorError, match="uncertain"):
        record_publish_ok(s, 1, external_run_exists=True)

    s = reconcile_uncertain_publish(s, 1, external_run_exists=True)
    assert get_generation(s, 1).outbox_status == "published"
    assert s.gh_publish_order == (1,)
    assert s.gh_published_gen == 1
    assert s.gh_gate_status == "none"

    s = record_publish_ok(s, 2, external_run_exists=False)
    assert s.gh_publish_order == (1, 2)
    assert s.gh_published_gen == 2
    assert s.gh_gate_status == "failure"

    s_miss = admit_trigger(_make_state(), "push")
    s_miss = claim_lease(s_miss, W1)
    s_miss = submit_test_verdict(s_miss, W1, 1, "success")
    s_miss = record_publish_uncertain(s_miss, 1, external_run_exists=False)
    s_miss = reconcile_uncertain_publish(s_miss, 1, external_run_exists=False)
    assert get_generation(s_miss, 1).outbox_status == "pending"
    with pytest.raises(CiReactorError, match="external"):
        record_publish_ok(s_miss, 1, external_run_exists=True)
    s_miss = record_publish_ok(s_miss, 1, external_run_exists=False)
    assert s_miss.gh_gate_status == "success"


def test_clock_and_lookup_errors_fail_loudly() -> None:
    s = _make_state()
    with pytest.raises(ValueError, match="ticks"):
        advance_clock(s, ticks=-1)
    with pytest.raises(KeyError):
        get_worker(s, "ci_worker.unknown")
    with pytest.raises(KeyError):
        get_generation(s, 99)
    with pytest.raises(CiReactorError, match="active generation"):
        expire_lease(s)
    with pytest.raises(CiReactorError, match="active generation"):
        submit_test_verdict(s, W1, 1, "success")
    with pytest.raises(CiReactorError, match="active"):
        resume_worker(s, W1)
    with pytest.raises(CiReactorError, match="uncertain"):
        reconcile_uncertain_publish(admit_trigger(s, "push"), 1, external_run_exists=False)
    with pytest.raises(CiReactorError, match="invalid test outcome"):
        s2 = claim_lease(admit_trigger(s, "push"), W1)
        submit_test_verdict(s2, W1, 1, "infra_error")  # type: ignore[arg-type]
    with pytest.raises(CiReactorError, match="invalid trigger"):
        admit_trigger(s, "workflow_dispatch")  # type: ignore[arg-type]


def test_pr_delivery_admission_equivalence_and_fail_closed_ready_for_review() -> None:
    s0 = _make_state()
    for action in ("opened", "synchronize", "reopened"):
        next_s, dec = admit_pr_action(s0, action)
        assert dec.admit_full_ci is True
        assert dec.run_ready_guards is True
        assert next_s.current_gen == 1

    draft_s, draft_dec = admit_pr_action(s0, "converted_to_draft")
    assert draft_dec.admit_full_ci is False
    assert draft_dec.run_ready_guards is False
    assert draft_s == s0

    missing_dec = evaluate_pr_delivery("ready_for_review", current_job_key=s0.job_key)
    assert missing_dec.admit_full_ci is True
    assert missing_dec.run_ready_guards is True
    assert "no verified Draft CI run" in missing_dec.reason

    with pytest.raises(CiReactorError, match="unsupported pull_request action"):
        evaluate_pr_delivery("labeled", current_job_key=s0.job_key)

    s_green = record_publish_ok(
        submit_test_verdict(claim_lease(admit_trigger(s0, "pull_request"), W1), W1, 1, "success"),
        1,
        external_run_exists=False,
    )
    unchanged = {
        "base_ref_changed": False,
        "workflow_def_changed": False,
        "draft_had_skipped_required_jobs": False,
    }
    reused_s, reused_dec = admit_pr_action(s_green, "ready_for_review", **unchanged)
    assert reused_dec.admit_full_ci is False
    assert reused_dec.run_ready_guards is True
    assert reused_dec.verified_green is True
    assert reused_s == s_green

    rerun_s, rerun_dec = admit_pr_action(
        s_green, "ready_for_review", **{**unchanged, "base_ref_changed": True}
    )
    assert rerun_dec.admit_full_ci is True
    assert rerun_dec.run_ready_guards is True
    assert rerun_dec.verified_green is False
    assert rerun_s.current_gen == 2

    for flag in unchanged:
        unknown_s, unknown_dec = admit_pr_action(
            s_green, "ready_for_review", **{**unchanged, flag: None}
        )
        assert unknown_dec.admit_full_ci is True
        assert unknown_dec.verified_green is False
        assert unknown_s.current_gen == 2

    s_in_flight = claim_lease(admit_trigger(s0, "pull_request"), W1)
    still_s, still_dec = admit_pr_action(s_in_flight, "ready_for_review", **unchanged)
    assert still_dec.admit_full_ci is False
    assert still_dec.verified_green is False
    assert still_s == s_in_flight

    for flag in unchanged:
        with pytest.raises(CiReactorError, match="cannot reuse in-flight generation 1"):
            admit_pr_action(s_in_flight, "ready_for_review", **{**unchanged, flag: True})
    with pytest.raises(CiReactorError, match="input equivalence is unproven"):
        admit_pr_action(s_in_flight, "ready_for_review")

    s_gen2_unpublished = submit_test_verdict(
        claim_lease(admit_rerequest(s_green), W1), W1, 2, "success"
    )
    assert s_gen2_unpublished.gh_gate_status == "success"
    assert s_gen2_unpublished.gh_published_gen == 1
    same_s, unpub_dec = admit_pr_action(s_gen2_unpublished, "ready_for_review", **unchanged)
    assert same_s == s_gen2_unpublished
    assert unpub_dec.admit_full_ci is False
    assert unpub_dec.verified_green is False

    # No prior generation admits gen 1 cleanly on ready_for_review.
    first_s, first_dec = admit_pr_action(s0, "ready_for_review")
    assert first_dec.admit_full_ci is True
    assert first_s.current_gen == 1
