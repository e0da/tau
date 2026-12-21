"""Integration & conformance tests for `RepoSystemModelExtractor` against the real `tau` repo."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tau.adapters.system_model.repo_extractor import RepoSystemModelExtractor
from tau.app import model as model_app
from tau.composition import process as build_process
from tau.testing.conformance.system_model import check_system_model_conformance
from tau.testing.fakes.system_model import FakeSystemModelPort

REPO_ROOT = Path(__file__).resolve().parents[2]
SYSTEM_MODEL_CUE = REPO_ROOT / "schemas" / "system_model.cue"


def test_fake_system_model_conformance() -> None:
    check_system_model_conformance(FakeSystemModelPort)


def test_repo_extractor_conformance() -> None:
    check_system_model_conformance(lambda: RepoSystemModelExtractor(process=build_process()))


def test_real_repo_reflexion_drift_is_zero() -> None:
    port = RepoSystemModelExtractor(process=build_process())
    report = model_app.drift(repo_root=REPO_ROOT, system_model=port)

    assert report.divergences == (), f"unexpected divergences: {report.divergences}"
    assert report.absences == (), f"unexpected absences: {report.absences}"


def test_system_model_loads_principal_authority_entities() -> None:
    port = RepoSystemModelExtractor(process=build_process())
    model = port.load_model(repo_root=REPO_ROOT)

    assert "boundary.primary" in model.trust_boundaries
    assert "boundary.external_advisory" in model.trust_boundaries
    assert "principal.human_sovereign" in model.principals
    assert "principal.integrator_app" in model.principals
    assert "principal.reviewer_app" in model.principals
    assert "repo_binding.primary_managed" in model.repo_authority_bindings
    assert "store.github_app_vault" in model.stores
    assert model.stores["store.github_app_vault"].hosted_by == "backing.host_vault"


@pytest.mark.parametrize(
    ("case_name", "overlay_cue", "expected_stderr"),
    [
        (
            "github_app_approve_pr",
            """
package schemas
system_model: principals: "principal.bad_reviewer": {
    kind: "github_app"
    trust_boundary: "boundary.primary"
    capabilities: ["approve_pr", "read_repo"]
    description: "Invalid app holding approve_pr"
}
""",
            "approve_pr",
        ),
        (
            "github_app_bypass_protect_main",
            """
package schemas
system_model: principals: "principal.bad_bypass": {
    kind: "github_app"
    trust_boundary: "boundary.primary"
    capabilities: ["bypass_protect_main"]
    description: "Invalid app holding bypass_protect_main"
}
""",
            "bypass_protect_main",
        ),
        (
            "cross_boundary_review_principal",
            """
package schemas
system_model: repo_authority_bindings: "repo_binding.cross_review": {
    trust_boundary: "boundary.primary"
    author_principal: "principal.integrator_app"
    review_principal: "principal.external_advisory_agent"
    approver_principal: "principal.human_sovereign"
    authority_profile: "three_principal"
}
""",
            "conflicting values",
        ),
        (
            "cross_boundary_author_principal",
            """
package schemas
system_model: repo_authority_bindings: "repo_binding.cross_author": {
    trust_boundary: "boundary.primary"
    author_principal: "principal.external_advisory_agent"
    approver_principal: "principal.human_sovereign"
    authority_profile: "three_principal"
}
""",
            "conflicting values",
        ),
        (
            "github_app_as_approver_in_three_principal",
            """
package schemas
system_model: repo_authority_bindings: "repo_binding.bad_approver": {
    trust_boundary: "boundary.primary"
    author_principal: "principal.integrator_app"
    review_principal: "principal.reviewer_app"
    approver_principal: "principal.reviewer_app"
    authority_profile: "three_principal"
}
""",
            "human_sovereign",
        ),
        (
            "author_equals_review_principal",
            """
package schemas
system_model: repo_authority_bindings: "repo_binding.same_author_review": {
    trust_boundary: "boundary.primary"
    author_principal: "principal.integrator_app"
    review_principal: "principal.integrator_app"
    approver_principal: "principal.human_sovereign"
    authority_profile: "three_principal"
}
""",
            "_distinct_author_reviewer",
        ),
        (
            "authority_profile_mismatch_with_trust_boundary",
            """
package schemas
system_model: repo_authority_bindings: "repo_binding.profile_mismatch": {
    trust_boundary: "boundary.primary"
    authority_profile: "advisory"
}
""",
            "conflicting values",
        ),
        (
            "vault_on_local_fs",
            """
package schemas
system_model: stores: "store.bad_github_app_vault": {
    role: "owner"
    scope: "fleet"
    hosted_by: "backing.local_fs"
    owner_process: "process.tau_server"
    bound_to: ["ex/lib/tau/adapters/github_app/vault.ex"]
    intent_owner: "maintainer"
}
""",
            "backing.local_fs",
        ),
    ],
)
def test_cue_vet_rejects_authority_and_placement_violations(
    tmp_path: Path,
    case_name: str,
    overlay_cue: str,
    expected_stderr: str,
) -> None:
    overlay_path = tmp_path / f"{case_name}.cue"
    overlay_path.write_text(overlay_cue, encoding="utf-8")
    result = subprocess.run(
        [
            "cue",
            "vet",
            "-c",
            str(REPO_ROOT / "schemas" / "policy_algebra.cue"),
            str(REPO_ROOT / "schemas" / "system_model_defs.cue"),
            str(SYSTEM_MODEL_CUE),
            str(overlay_path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0, f"expected CUE vet failure for {case_name}"
    assert expected_stderr in result.stderr, (
        f"expected {expected_stderr!r} in stderr for {case_name}, got:\n{result.stderr}"
    )
