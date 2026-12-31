"""Executable Model 0028 bindings for the fleet publication claim."""

from pathlib import Path

from pytest_bdd import given, scenarios, then, when

from tau.testing.quint import QuintResult, run_quint_test

ROOT = Path(__file__).resolve().parents[2]
MODEL = ROOT / "models/fleet_ci_reactor/fleet_ci_reactor.qnt"

scenarios(str(ROOT / "docs/specs/fleet-ci-publication.feature"))


@given("a terminal verdict with a pending publish intent", target_fixture="claim_witness")
def pending_intent() -> str:
    return "exclusivePublicationClaimTest"


@given(
    "a broker has claimed the first publish intent for a job key", target_fixture="claim_witness"
)
def first_claim() -> str:
    return "orderedPublicationClaimTest"


@given("a broker reserved a create without a confirmed response", target_fixture="claim_witness")
def lost_response() -> str:
    return "missingCheckDoesNotAuthorizeAnotherCreateTest"


@given(
    "the first page contains an uncertain create GitHub cannot yet confirm",
    target_fixture="claim_witness",
)
def open_page() -> str:
    return "unresolvedIntentDoesNotStarveIndependentJobTest"


@given("the journal still has open publish intents", target_fixture="claim_witness")
def durable_open_intents() -> str:
    return "restartSweepsDurableIntentsTest"


@given("the journal release has a trusted repository policy", target_fixture="claim_witness")
def trusted_repository_policy() -> str:
    return "onlyOptedInPrivateRepositoriesPublishTest"


@when("two brokers claim its exact external_id", target_fixture="publication_result")
@when("GitHub does not list a matching Check Run", target_fixture="publication_result")
@when("publication is enabled for the release", target_fixture="publication_result")
@when(
    "the broker loses its place in the current publication sweep",
    target_fixture="publication_result",
)
@when(
    "the broker attempts the page and resumes after its last intent",
    target_fixture="publication_result",
)
@when(
    "a later generation commits a verdict for the same job key", target_fixture="publication_result"
)
def run_publication_witness(claim_witness: str) -> QuintResult:
    return run_quint_test(MODEL, match=f"^{claim_witness}$", seed="0x28")


@then("only one broker gets a grant and the intent remains uncertain until confirmed")
@then("direct confirmation of an unclaimed intent is refused")
@then("the later publish claim is refused until the older Check Run is confirmed")
@then("the intent remains uncertain and a second create is refused")
@then("the next page reaches an independent verdict")
@then("a fresh sweep can retry confirmation of the uncertain create")
@then("it starts again from the first open intent")
@then("only opted-in private repositories have a publisher")
def witness_passes(claim_witness: str, publication_result: QuintResult) -> None:
    output = publication_result.stdout + publication_result.stderr
    assert publication_result.ok and claim_witness in output, output
