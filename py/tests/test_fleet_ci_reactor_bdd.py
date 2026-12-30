"""Executable pytest-bdd bindings for docs/specs/fleet-ci-reactor.feature (#788)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pytest_bdd import given, parsers, scenarios, then, when

from tau.contracts.fleet_ci import CiJobKey, CiPrDeliveryDecision, CiReactorPolicy, CiWorkerState
from tau.domain.fleet_ci import (
    admit_pr_action,
    admit_trigger,
    claim_lease,
    evaluate_pr_delivery,
    init_reactor,
    record_publish_ok,
    submit_test_verdict,
)
from tau.testing.quint import run_quint_invariant

REPO_ROOT = Path(__file__).resolve().parents[2]
MODEL_DIR = REPO_ROOT / "models" / "fleet_ci_reactor"
MODEL_FILE = MODEL_DIR / "fleet_ci_reactor.qnt"
DEFECTS_FILE = MODEL_DIR / "fleet_ci_reactor_defects.qnt"

scenarios(str(REPO_ROOT / "docs" / "specs" / "fleet-ci-reactor.feature"))


@given("the Model 0028 fleet CI reactor is initialized", target_fixture="model_ctx")
def init_model_ctx() -> dict[str, Path]:
    return {"model": MODEL_FILE, "defects": DEFECTS_FILE}


@when("both push and pull request deliveries arrive for the same job key without a rerequest")
@when("an authenticated same-SHA rerequest arrives after generation 1 completes")
@when("a busy Tier-1 worker is paused and completes its active lease into paused state")
@when("Tier-2 competes for a queued generation under priority failover rules")
@when(
    "a lease expires and is reclaimed with a higher monotonic lease_epoch "
    "while the former owner submits a stale verdict"
)
@when("a GitHub Check Run create response is lost and the broker reconciles by external_id")
@when("recoverable infrastructure failures exhaust the bounded retry budget")
@when(
    "ready_for_review arrives after Draft PR generation 1 is already green on the same commit SHA"
)
def model_explores_scenario(model_ctx: dict[str, Path]) -> None:
    assert model_ctx["model"].is_file()
    assert model_ctx["defects"].is_file()


@then(parsers.parse('the model reaches the "{witness}" outcome'))
def check_progress_witness(model_ctx: dict[str, Path], witness: str) -> None:
    res = run_quint_invariant(
        model_ctx["defects"],
        main="fleet_ci_reactor_defects",
        step="step",
        invariant=witness,
        max_samples=2000,
        max_steps=45,
        seed="0x28",
        verbosity=1,
    )
    assert not res.ok and res.status == "violation", (
        f"Expected progress witness {witness} to be reached:\n{res.stdout}{res.stderr}"
    )


@then(parsers.parse('the safety invariant "{invariant}" holds'))
def check_safety_invariant(model_ctx: dict[str, Path], invariant: str) -> None:
    res = run_quint_invariant(
        model_ctx["model"],
        invariant=invariant,
        max_samples=1500,
        max_steps=40,
        seed="0x28",
        verbosity=1,
    )
    assert res.ok, f"Expected safety invariant {invariant} to hold:\n{res.stdout}{res.stderr}"


def _job_key(tag: str) -> CiJobKey:
    return CiJobKey(repository_id="org/repo", commit_sha=tag * 40, check_name="ci/fleet")


def _make_draft_state(tag: str, *, outcome: str) -> dict[str, Any]:
    policy = CiReactorPolicy(
        priority_grace_ticks=2,
        heartbeat_ttl_ticks=2,
        lease_ttl_ticks=2,
        max_infra_retries=2,
    )
    state = init_reactor(
        _job_key(tag),
        policy,
        (CiWorkerState("ci_worker.tier1_primary", priority=1),),
    )
    state = admit_trigger(state, "pull_request")
    state = claim_lease(state, "ci_worker.tier1_primary")
    if outcome != "pending":
        state = submit_test_verdict(
            state, "ci_worker.tier1_primary", 1, "success" if outcome == "success" else "failure"
        )
        state = record_publish_ok(state, 1, external_run_exists=False)
    return {"state": state, "decision": None, "next_state": None}


@given(
    parsers.parse('a green verified Draft PR reactor state for commit "{tag}"'),
    target_fixture="pr_ctx",
)
def green_draft_state(tag: str) -> dict[str, Any]:
    return _make_draft_state(tag, outcome="success")


@given(
    parsers.parse('a failed Draft PR reactor state for commit "{tag}"'),
    target_fixture="pr_ctx",
)
def failed_draft_state(tag: str) -> dict[str, Any]:
    return _make_draft_state(tag, outcome="failure")


@when(
    parsers.parse(
        'ready_for_review is evaluated with commit "{tag}", base_ref_changed {base_changed}, '
        "workflow_def_changed {wf_changed}, and draft_had_skipped_required_jobs {draft_skipped}"
    )
)
def evaluate_ready_delivery(
    pr_ctx: dict[str, Any],
    tag: str,
    base_changed: str,
    wf_changed: str,
    draft_skipped: str,
) -> None:
    base_flag = base_changed == "true"
    wf_flag = wf_changed == "true"
    skip_flag = draft_skipped == "true"
    state = pr_ctx["state"]
    current_key = _job_key(tag)
    decision: CiPrDeliveryDecision = evaluate_pr_delivery(
        "ready_for_review",
        current_job_key=current_key,
        prior_verified_state=state,
        base_ref_changed=base_flag,
        workflow_def_changed=wf_flag,
        draft_had_skipped_required_jobs=skip_flag,
    )
    pr_ctx["decision"] = decision
    if current_key == state.job_key:
        next_state, _ = admit_pr_action(
            state,
            "ready_for_review",
            base_ref_changed=base_flag,
            workflow_def_changed=wf_flag,
            draft_had_skipped_required_jobs=skip_flag,
        )
        pr_ctx["next_state"] = next_state


@then("full CI re-execution is not admitted")
def assert_not_admitted(pr_ctx: dict[str, Any]) -> None:
    assert pr_ctx["decision"].admit_full_ci is False


@then(parsers.parse('full CI re-execution is admitted with reason containing "{fragment}"'))
def assert_admitted_with_reason(pr_ctx: dict[str, Any], fragment: str) -> None:
    decision: CiPrDeliveryDecision = pr_ctx["decision"]
    assert decision.admit_full_ci is True
    assert fragment in decision.reason


@then("ready-only guards are required to run fresh")
def assert_ready_guards_fresh(pr_ctx: dict[str, Any]) -> None:
    assert pr_ctx["decision"].run_ready_guards is True


@then("the reactor keeps a single verified generation")
def assert_single_gen_preserved(pr_ctx: dict[str, Any]) -> None:
    next_state = pr_ctx["next_state"]
    assert next_state is not None
    assert next_state.current_gen == 1
    assert len(next_state.generations) == 1
    assert next_state.gh_gate_status == "success"


@given(
    parsers.parse('an in-flight Draft PR reactor state for commit "{tag}"'),
    target_fixture="pr_ctx",
)
def pending_draft_state(tag: str) -> dict[str, Any]:
    return _make_draft_state(tag, outcome="pending")


@when(
    parsers.parse(
        'ready_for_review is evaluated for commit "{tag}" without input equivalence evidence'
    )
)
def evaluate_ready_without_evidence(pr_ctx: dict[str, Any], tag: str) -> None:
    pr_ctx["decision"] = evaluate_pr_delivery(
        "ready_for_review", current_job_key=_job_key(tag), prior_verified_state=pr_ctx["state"]
    )


@then(parsers.parse('the reactor keeps the same generation with a "{gate}" gate'))
def assert_same_generation(pr_ctx: dict[str, Any], gate: str) -> None:
    state = pr_ctx["next_state"]
    assert state == pr_ctx["state"]
    assert state.current_gen == 1
    assert state.gh_gate_status == gate


@then("the decision does not verify green CI")
def assert_no_verified_green(pr_ctx: dict[str, Any]) -> None:
    assert pr_ctx["decision"].verified_green is False
