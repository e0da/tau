"""Integration & conformance tests for `RepoSystemModelExtractor` against the real `tau` repo."""

from __future__ import annotations

from pathlib import Path

from tau.adapters.system_model.repo_extractor import RepoSystemModelExtractor
from tau.app import model as model_app
from tau.composition import process as build_process
from tau.testing.conformance.system_model import check_system_model_conformance
from tau.testing.fakes.system_model import FakeSystemModelPort

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_fake_system_model_conformance() -> None:
    check_system_model_conformance(FakeSystemModelPort)


def test_repo_extractor_conformance() -> None:
    check_system_model_conformance(lambda: RepoSystemModelExtractor(process=build_process()))


def test_real_repo_reflexion_drift_catches_known_649_and_otp_divergences() -> None:
    port = RepoSystemModelExtractor(process=build_process())
    report = model_app.drift(repo_root=REPO_ROOT, system_model=port)

    divergence_subjects = {d.subject_id for d in report.divergences}
    divergence_messages = "\n".join(d.message for d in report.divergences)

    # Known #649 local-disk store divergences in Python adapters/app:
    for store_id in (
        "store.deck_state",
        "store.classification_telemetry",
        "store.usage_metrics",
        "store.ci_telemetry",
        "store.agent_mail",
        "store.gate_ladder",
    ):
        assert store_id in divergence_subjects, f"expected local-disk divergence for {store_id}"

    # Known unwired Elixir OTP modules:
    assert "Tau.Adapters.Journal.OutboxRelay" in divergence_messages
    assert "Tau.Composition.Dashboard" in divergence_messages
    assert report.open_defeater_count >= 1
