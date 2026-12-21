"""CUE validation tests for `schemas/security_model.cue` (e0da/tau#674)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SECURITY_SCHEMA = REPO_ROOT / "schemas" / "security_model.cue"


def _vet_snippet(tmp_path: Path, snippet: str) -> subprocess.CompletedProcess[str]:
    fixture = tmp_path / "fixture.cue"
    fixture.write_text(f"package schemas\n\n{snippet}\n", encoding="utf-8")
    return subprocess.run(
        ["cue", "vet", "-c", str(SECURITY_SCHEMA), str(fixture)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def test_security_model_vets_cleanly_in_schemas_package() -> None:
    vet = subprocess.run(
        ["cue", "vet", "-c", "./schemas"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert vet.returncode == 0, vet.stderr

    exported = subprocess.run(
        ["cue", "export", "./schemas", "-e", "security_model"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    data = json.loads(exported.stdout)
    assert "crypto.symmetric_aead" in data["crypto_floors"]
    assert "crypto.signatures" in data["crypto_floors"]
    assert "crypto.key_exchange" in data["crypto_floors"]
    assert data["crypto_floors"]["crypto.github_app_jwt"]["min_security_bits"] == 112
    assert data["crypto_floors"]["crypto.hashing"]["min_security_bits"] == 128
    assert "threat.weak_crypto_regression" in data["threat_controls"]


@pytest.mark.parametrize(
    "data_class",
    ["public", "internal", "confidential", "restricted", "secret"],
)
def test_valid_data_classes_pass(tmp_path: Path, data_class: str) -> None:
    snippet = f"""
    sample_class: #DataClass & "{data_class}"
    sample_ext: #DataClassExtension & {{
        label:       "overlay_custom_tier"
        maps_to:     "{data_class}"
        description: "Overlay-local classification mapped to base tau class."
    }}
    """
    proc = _vet_snippet(tmp_path, snippet)
    assert proc.returncode == 0, proc.stderr


def test_valid_data_handling_policies_pass(tmp_path: Path) -> None:
    snippet = """
    secret_policy: #DataHandlingPolicy & {
        data_class:               "secret"
        metadata_class:           "restricted"
        persist_in_journal:       false
        log_redacted:             true
        encryption_in_transit:    "tls13_hybrid_pqc"
        encryption_at_rest:       "host_vault"
        allow_local_fs_for_fleet: false
    }
    metadata_secret_policy: #DataHandlingPolicy & {
        data_class:               "public"
        metadata_class:           "secret"
        persist_in_journal:       false
        log_redacted:             true
        encryption_in_transit:    "wireguard"
        encryption_at_rest:       "aes256_gcm"
        allow_local_fs_for_fleet: false
    }
    public_policy: #DataHandlingPolicy & {
        data_class:               "public"
        metadata_class:           "public"
        persist_in_journal:       true
        log_redacted:             false
        encryption_in_transit:    "none"
        encryption_at_rest:       "none"
        allow_local_fs_for_fleet: true
    }
    """
    proc = _vet_snippet(tmp_path, snippet)
    assert proc.returncode == 0, proc.stderr


def test_valid_crypto_floors_and_threat_controls_pass(tmp_path: Path) -> None:
    snippet = """
    pqc_sig: #CryptoFloor & {
        algorithm_class:     "signature"
        control_scope:       "owned"
        min_classical_floor: "Ed25519"
        pqc_target:          "SLH-DSA-SHA2-256s"
        min_security_bits:   128
        standards:           ["NIST_FIPS_205", "CNSA_2_0"]
        banned_primitives:   ["ssh-rsa", "PKCS1v15"]
        description:         "Lattice-independent hash-based signature fallback (FIPS 205)."
    }
    ext_jwt: #CryptoFloor & {
        algorithm_class:     "signature"
        control_scope:       "external_assumption"
        min_classical_floor: "RS256-RSA2048+"
        pqc_target:          "ML-DSA-87"
        min_security_bits:   112
        standards:           ["NIST_SP_800_57", "NIST_IR_8547"]
        banned_primitives:   ["RSA-1024", "none"]
        max_ttl_seconds:     600
        sunset_trigger:      "Upstream platform adds EdDSA/ML-DSA JWT support."
        description:         "External JWT mandate with strict TTL."
    }
    threat: #ThreatControl & {
        id:                     "threat.credential_replay"
        stride:                 "spoofing"
        title:                  "Replay of short-lived bearer token across boundary"
        min_data_class:         "secret"
        trust_boundary:         "trust_boundary.privileged_host"
        verification_mechanism: "conformance_test"
        enforced_by:            "py/tests/test_crypto_policy.py"
        mitigation:             "Enforce <= 600s token TTL and audience binding."
        crypto_floor_ref:       "crypto.github_app_jwt"
    }
    """
    proc = _vet_snippet(tmp_path, snippet)
    assert proc.returncode == 0, proc.stderr


@pytest.mark.parametrize(
    ("case_name", "snippet", "expected_err"),
    [
        (
            "unknown_data_class",
            'bad_class: #DataClass & "top_secret"',
            "bad_class",
        ),
        (
            "invalid_overlay_data_class_extension",
            """
            security_model: data_class_extensions: "bad_ext": {
                label:       "bad_ext"
                maps_to:     "not_a_base_class"
                description: "Invalid overlay mapping must fail cue vet."
            }
            """,
            "maps_to",
        ),
        (
            "secret_persisted_in_journal",
            """
            bad_secret: #DataHandlingPolicy & {
                data_class:               "secret"
                metadata_class:           "secret"
                persist_in_journal:       true
                log_redacted:             true
                encryption_in_transit:    "tls13_hybrid_pqc"
                encryption_at_rest:       "host_vault"
                allow_local_fs_for_fleet: false
            }
            """,
            "persist_in_journal",
        ),
        (
            "secret_unredacted_logs",
            """
            bad_secret: #DataHandlingPolicy & {
                data_class:               "secret"
                metadata_class:           "secret"
                persist_in_journal:       false
                log_redacted:             false
                encryption_in_transit:    "wireguard"
                encryption_at_rest:       "aes256_gcm"
                allow_local_fs_for_fleet: false
            }
            """,
            "log_redacted",
        ),
        (
            "secret_unencrypted_transit",
            """
            bad_secret: #DataHandlingPolicy & {
                data_class:               "secret"
                metadata_class:           "secret"
                persist_in_journal:       false
                log_redacted:             true
                encryption_in_transit:    "none"
                encryption_at_rest:       "host_vault"
                allow_local_fs_for_fleet: false
            }
            """,
            "encryption_in_transit",
        ),
        (
            "secret_classical_tls13_rejected",
            """
            bad_secret: #DataHandlingPolicy & {
                data_class:               "secret"
                metadata_class:           "internal"
                persist_in_journal:       false
                log_redacted:             true
                encryption_in_transit:    "tls13"
                encryption_at_rest:       "host_vault"
                allow_local_fs_for_fleet: false
            }
            """,
            "encryption_in_transit",
        ),
        (
            "public_data_with_secret_metadata_enforces_secret_controls",
            """
            bad_meta: #DataHandlingPolicy & {
                data_class:               "public"
                metadata_class:           "secret"
                persist_in_journal:       true
                log_redacted:             false
                encryption_in_transit:    "none"
                encryption_at_rest:       "none"
                allow_local_fs_for_fleet: true
            }
            """,
            "persist_in_journal",
        ),
        (
            "secret_local_fs_fleet",
            """
            bad_secret: #DataHandlingPolicy & {
                data_class:               "secret"
                metadata_class:           "secret"
                persist_in_journal:       false
                log_redacted:             true
                encryption_in_transit:    "tls13_hybrid_pqc"
                encryption_at_rest:       "host_vault"
                allow_local_fs_for_fleet: true
            }
            """,
            "allow_local_fs_for_fleet",
        ),
        (
            "weak_crypto_floor_md5",
            """
            bad_floor: #CryptoFloor & {
                algorithm_class:     "hash"
                control_scope:       "owned"
                min_classical_floor: "MD5"
                pqc_target:          "SHA-384"
                min_security_bits:   128
                standards:           ["NIST_FIPS_180_4"]
                banned_primitives:   []
                description:         "Invalid MD5 floor."
            }
            """,
            "min_classical_floor",
        ),
        (
            "weak_crypto_floor_sha1",
            """
            bad_floor: #CryptoFloor & {
                algorithm_class:     "hash"
                control_scope:       "owned"
                min_classical_floor: "SHA-1"
                pqc_target:          "SHA-384"
                min_security_bits:   128
                standards:           ["NIST_FIPS_180_4"]
                banned_primitives:   []
                description:         "Invalid SHA-1 floor."
            }
            """,
            "min_classical_floor",
        ),
        (
            "owned_floor_112_bits_rejected",
            """
            bad_floor: #CryptoFloor & {
                algorithm_class:     "signature"
                control_scope:       "owned"
                min_classical_floor: "Ed25519"
                pqc_target:          "Ed25519+ML-DSA-65"
                min_security_bits:   112
                standards:           ["NIST_FIPS_204"]
                banned_primitives:   ["ssh-rsa"]
                description:         "Owned floors require >= 128 bits."
            }
            """,
            "min_security_bits",
        ),
        (
            "weak_aead_128_bits",
            """
            bad_floor: #CryptoFloor & {
                algorithm_class:     "symmetric_aead"
                control_scope:       "owned"
                min_classical_floor: "AES-256-GCM"
                pqc_target:          "AES-256-GCM"
                min_security_bits:   128
                standards:           ["NIST_FIPS_197"]
                banned_primitives:   ["ECB"]
                description:         "Symmetric AEAD requires >= 256 bits."
            }
            """,
            "min_security_bits",
        ),
        (
            "rs256_falsely_marked_owned",
            """
            bad_floor: #CryptoFloor & {
                algorithm_class:     "signature"
                control_scope:       "owned"
                min_classical_floor: "RS256-RSA2048+"
                pqc_target:          "Ed25519+ML-DSA-65"
                min_security_bits:   112
                standards:           ["NIST_IR_8547"]
                banned_primitives:   ["RSA-1024"]
                description:         "RS256 cannot be claimed as an owned floor."
            }
            """,
            "control_scope",
        ),
        (
            "external_assumption_missing_sunset_trigger",
            """
            bad_floor: #CryptoFloor & {
                algorithm_class:     "signature"
                control_scope:       "external_assumption"
                min_classical_floor: "RS256-RSA2048+"
                pqc_target:          "Ed25519+ML-DSA-65"
                min_security_bits:   112
                standards:           ["NIST_IR_8547"]
                banned_primitives:   ["RSA-1024"]
                description:         "Missing sunset_trigger."
            }
            """,
            "sunset_trigger",
        ),
        (
            "invalid_stride_category",
            """
            bad_threat: #ThreatControl & {
                id:                     "threat.bad_stride"
                stride:                 "unknown_category"
                title:                  "Invalid STRIDE"
                min_data_class:         "internal"
                verification_mechanism: "ast_policy"
                enforced_by:            "py/tests/test_crypto_policy.py"
                mitigation:             "None"
            }
            """,
            "stride",
        ),
        (
            "invalid_threat_id_prefix",
            """
            bad_threat: #ThreatControl & {
                id:                     "bad_prefix"
                stride:                 "tampering"
                title:                  "Missing threat. prefix"
                min_data_class:         "internal"
                verification_mechanism: "ast_policy"
                enforced_by:            "py/tests/test_crypto_policy.py"
                mitigation:             "None"
            }
            """,
            "id",
        ),
        (
            "threat_control_key_id_mismatch",
            """
            security_model: threat_controls: "threat.key_one": {
                id:                     "threat.key_two"
                stride:                 "tampering"
                title:                  "Mismatched map key and id"
                min_data_class:         "internal"
                verification_mechanism: "ast_policy"
                enforced_by:            "py/tests/test_crypto_policy.py"
                mitigation:             "None"
            }
            """,
            "id",
        ),
        (
            "threat_control_dangling_crypto_floor_ref",
            """
            security_model: threat_controls: "threat.dangling_ref": {
                id:                     "threat.dangling_ref"
                stride:                 "tampering"
                title:                  "References nonexistent crypto floor"
                min_data_class:         "internal"
                verification_mechanism: "ast_policy"
                enforced_by:            "py/tests/test_crypto_policy.py"
                mitigation:             "None"
                crypto_floor_ref:       "crypto.does_not_exist"
            }
            """,
            "crypto_floor_ref",
        ),
    ],
)
def test_invalid_security_model_instances_fail_cue_vet(
    tmp_path: Path,
    case_name: str,
    snippet: str,
    expected_err: str,
) -> None:
    proc = _vet_snippet(tmp_path, snippet)
    assert proc.returncode != 0, (
        f"expected negative case {case_name!r} to fail cue vet, but it passed"
    )
    assert expected_err in proc.stderr, (
        f"expected {expected_err!r} in stderr for {case_name!r}, got:\n{proc.stderr}"
    )
