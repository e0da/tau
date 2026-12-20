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


def test_real_repo_reflexion_drift_is_zero() -> None:
    port = RepoSystemModelExtractor(process=build_process())
    report = model_app.drift(repo_root=REPO_ROOT, system_model=port)

    assert report.divergences == (), f"unexpected divergences: {report.divergences}"
    assert report.absences == (), f"unexpected absences: {report.absences}"
