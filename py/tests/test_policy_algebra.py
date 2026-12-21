"""CUE conformance tests for `schemas/policy_algebra.cue` and `#PolicySubject` (#680)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
POLICY_SCHEMA = REPO_ROOT / "schemas" / "policy_algebra.cue"
SYSTEM_MODEL_DEFS = REPO_ROOT / "schemas" / "system_model_defs.cue"
SYSTEM_MODEL_DATA = REPO_ROOT / "schemas" / "system_model.cue"


def _vet_overlay(tmp_path: Path, cue_snippet: str) -> subprocess.CompletedProcess[str]:
    overlay = tmp_path / "overlay.cue"
    overlay.write_text(f"package schemas\n\n{cue_snippet}\n", encoding="utf-8")
    return subprocess.run(
        [
            "cue",
            "vet",
            "-c",
            str(POLICY_SCHEMA),
            str(SYSTEM_MODEL_DEFS),
            str(SYSTEM_MODEL_DATA),
            str(overlay),
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize(
    ("case_id", "snippet"),
    [
        (
            "fleet_owner_archetype_on_local_fs",
            """
            system_model: stores: "store.bad_fleet_local": {
                archetype:     "archetype.fleet_owner_store"
                role:          "cache"
                scope:         "machine"
                hosted_by:     "backing.local_fs"
                owner_process: "process.tau_cli"
                bound_to:      ["py/tau/adapters/telemetry.py"]
                intent_owner:  "maintainer"
            }
            """,
        ),
        (
            "exempt_guaranteed_trait",
            """
            system_model: stores: "store.bad_guaranteed_exemption": {
                archetype:     "archetype.fleet_owner_store"
                role:          "cache"
                scope:         "machine"
                hosted_by:     "backing.local_fs"
                owner_process: "process.tau_cli"
                bound_to:      ["py/tau/adapters/telemetry.py"]
                intent_owner:  "maintainer"
                exemptions: [{
                    trait:         "trait.fleet_owner_no_local_fs"
                    reason:        "intentional_tradeoff"
                    justification: "Attempt to bypass a guaranteed invariant."
                    owner:         "maintainer"
                }]
            }
            """,
        ),
        (
            "exempt_undeclared_trait",
            """
            system_model: {
                traits: "trait.optional_audit": {
                    guaranteed:  false
                    description: "Optional audit trait."
                    #constraint: {
                        owner_process!: "process.tau_server"
                        ...
                    }
                }
                stores: "store.bad_undeclared_exemption": {
                    role:          "cache"
                    scope:         "machine"
                    hosted_by:     "backing.local_fs"
                    owner_process: "process.tau_cli"
                    bound_to:      ["py/tau/adapters/telemetry.py"]
                    intent_owner:  "maintainer"
                    exemptions: [{
                        trait:         "trait.optional_audit"
                        reason:        "structural_inapplicability"
                        justification: "Trait was never declared on this store."
                        owner:         "maintainer"
                    }]
                }
            }
            """,
        ),
        (
            "agent_intentional_tradeoff",
            """
            system_model: {
                traits: "trait.prefer_postgres": {
                    guaranteed:  false
                    description: "Prefer PostgreSQL for non-local stores."
                    #constraint: {
                        hosted_by!: "backing.postgres"
                        ...
                    }
                }
                stores: "store.bad_agent_tradeoff": {
                    extra_traits: {"trait.prefer_postgres": true}
                    role:          "cache"
                    scope:         "machine"
                    hosted_by:     "backing.local_fs"
                    owner_process: "process.tau_cli"
                    bound_to:      ["py/tau/adapters/telemetry.py"]
                    intent_owner:  "agent"
                    exemptions: [{
                        trait:         "trait.prefer_postgres"
                        reason:        "intentional_tradeoff"
                        justification: "Agent attempting maintainer-only exemption."
                        owner:         "agent"
                    }]
                }
            }
            """,
        ),
        (
            "misspelled_field_on_store",
            """
            system_model: stores: "store.bad_typo_field": {
                archtype:      "archetype.fleet_owner_store"
                role:          "cache"
                scope:         "machine"
                hosted_by:     "backing.local_fs"
                owner_process: "process.tau_cli"
                bound_to:      ["py/tau/adapters/telemetry.py"]
                intent_owner:  "maintainer"
            }
            """,
        ),
        (
            "unknown_trait_in_unused_archetype",
            """
            system_model: archetypes: "archetype.bad_unused": {
                description: "Unused archetype referencing an undefined trait."
                traits: {
                    "trait.does_not_exist": true
                }
            }
            """,
        ),
        (
            "cross_variant_field_on_exemption",
            """
            system_model: {
                traits: "trait.prefer_postgres": {
                    guaranteed:  false
                    description: "Prefer PostgreSQL."
                    #constraint: {
                        hosted_by!: "backing.postgres"
                        ...
                    }
                }
                stores: "store.bad_exemption_field": {
                    extra_traits: {"trait.prefer_postgres": true}
                    role:          "cache"
                    scope:         "machine"
                    hosted_by:     "backing.local_fs"
                    owner_process: "process.tau_cli"
                    bound_to:      ["py/tau/adapters/telemetry.py"]
                    intent_owner:  "maintainer"
                    exemptions: [{
                        trait:         "trait.prefer_postgres"
                        reason:        "intentional_tradeoff"
                        justification: "Includes a field from another exemption variant."
                        owner:         "maintainer"
                        mandate_ref:   "SEC-123"
                    }]
                }
            }
            """,
        ),
        (
            "missing_required_field_in_trait_constraint",
            """
            system_model: {
                traits: "trait.require_archetype": {
                    guaranteed:  false
                    description: "Requires archetype field to be present."
                    #constraint: {
                        archetype!: #ArchetypeId
                        ...
                    }
                }
                stores: "store.missing_required_field": {
                    extra_traits: {"trait.require_archetype": true}
                    role:          "cache"
                    scope:         "machine"
                    hosted_by:     "backing.local_fs"
                    owner_process: "process.tau_cli"
                    bound_to:      ["py/tau/adapters/telemetry.py"]
                    intent_owner:  "maintainer"
                }
            }
            """,
        ),
    ],
)
def test_policy_algebra_rejects_invalid_subjects(
    tmp_path: Path, case_id: str, snippet: str
) -> None:
    result = _vet_overlay(tmp_path, snippet)
    assert result.returncode != 0, (
        f"cue vet unexpectedly accepted invalid policy subject {case_id!r}"
    )


def test_valid_non_guaranteed_exemption_passes_vet_and_export(tmp_path: Path) -> None:
    snippet = """
    system_model: {
        traits: "trait.prefer_postgres": {
            guaranteed:  false
            description: "Prefer PostgreSQL backing service unless exempted."
            #constraint: {
                hosted_by!: "backing.postgres"
                ...
            }
        }
        stores: "store.exempted_cache": {
            extra_traits: {"trait.prefer_postgres": true}
            role:          "cache"
            scope:         "machine"
            hosted_by:     "backing.local_fs"
            owner_process: "process.tau_cli"
            bound_to:      ["py/tau/adapters/telemetry.py"]
            intent_owner:  "maintainer"
            exemptions: [{
                trait:         "trait.prefer_postgres"
                reason:        "intentional_tradeoff"
                justification: "Machine-local cache intentionally avoids network roundtrips."
                owner:         "maintainer"
            }]
        }
    }
    """
    vet_result = _vet_overlay(tmp_path, snippet)
    assert vet_result.returncode == 0, f"expected valid exemption to pass:\n{vet_result.stderr}"

    overlay = tmp_path / "overlay.cue"
    export_result = subprocess.run(
        [
            "cue",
            "export",
            "-e",
            'system_model.stores."store.exempted_cache"',
            str(POLICY_SCHEMA),
            str(SYSTEM_MODEL_DEFS),
            str(SYSTEM_MODEL_DATA),
            str(overlay),
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    exported = json.loads(export_result.stdout)
    assert exported["hosted_by"] == "backing.local_fs"
    assert exported["exemptions"][0]["trait"] == "trait.prefer_postgres"


def test_overlay_custom_trait_archetype_and_facet_passes(tmp_path: Path) -> None:
    snippet = """
    system_model: {
        traits: "trait.overlay_nats_backed": {
            guaranteed:  false
            description: "Overlay store backed by NATS JetStream."
            #constraint: {
                hosted_by!: "backing.nats"
                ...
            }
        }
        archetypes: "archetype.overlay_kv_store": {
            description: "Overlay JetStream KV store."
            traits: {
                "trait.overlay_nats_backed": true
            }
        }
        stores: "store.overlay_kv": {
            archetype:     "archetype.overlay_kv_store"
            role:          "cache"
            scope:         "fleet"
            hosted_by:     "backing.nats"
            owner_process: "process.tau_server"
            bound_to:      ["py/tau/adapters/bus/nats.py"]
            intent_owner:  "maintainer"
        }
    }
    """
    result = _vet_overlay(tmp_path, snippet)
    assert result.returncode == 0, f"expected overlay trait/archetype to pass:\n{result.stderr}"


def test_unknown_trait_in_extra_traits_and_exemption_fails_cue_vet(tmp_path: Path) -> None:
    """Pass 2 Red-Team regression: undefined trait in extra_traits+exemptions must fail."""
    snippet = """
    system_model: stores: "store.unknown_extra_trait": {
        role:          "cache"
        scope:         "machine"
        hosted_by:     "backing.local_fs"
        owner_process: "process.tau_cli"
        bound_to:      ["py/tau/adapters/telemetry.py"]
        intent_owner:  "maintainer"
        extra_traits: {"trait.does_not_exist": true}
        exemptions: [{
            trait:         "trait.does_not_exist"
            reason:        "intentional_tradeoff"
            justification: "Trying to bypass undefined trait lookup"
            owner:         "maintainer"
        }]
    }
    """
    proc = _vet_overlay(tmp_path, snippet)
    assert proc.returncode != 0, proc.stdout + proc.stderr
    assert "extra_traits" in proc.stderr and "field not allowed" in proc.stderr, proc.stderr
    assert "exemptions" in proc.stderr and "empty disjunction" in proc.stderr, proc.stderr


def test_unknown_trait_in_standalone_exemption_fails_cue_vet(tmp_path: Path) -> None:
    """An exemption referencing an undefined trait ID must fail cue vet -c."""
    snippet = """
    system_model: stores: "store.unknown_exemption_trait": {
        role:          "cache"
        scope:         "machine"
        hosted_by:     "backing.local_fs"
        owner_process: "process.tau_cli"
        bound_to:      ["py/tau/adapters/telemetry.py"]
        intent_owner:  "maintainer"
        exemptions: [{
            trait:         "trait.does_not_exist"
            reason:        "intentional_tradeoff"
            justification: "Bogus trait reference"
            owner:         "maintainer"
        }]
    }
    """
    proc = _vet_overlay(tmp_path, snippet)
    assert proc.returncode != 0, proc.stdout + proc.stderr
    assert "exemptions" in proc.stderr and "empty disjunction" in proc.stderr, proc.stderr
