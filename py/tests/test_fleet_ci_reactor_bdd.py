"""Executable pytest-bdd bindings for docs/specs/fleet-ci-reactor.feature (#788)."""

from __future__ import annotations

from pathlib import Path

from pytest_bdd import given, parsers, scenarios, then, when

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
