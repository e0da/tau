from __future__ import annotations

import subprocess
import zipfile
from pathlib import Path

import pytest

from tau.contracts.assurance import assurance_schema_text

REPO_ROOT = Path(__file__).resolve().parents[2]
ASSURANCE_SCHEMA = REPO_ROOT / "schemas" / "assurance.cue"


def _vet_assurance_candidate(tmp_path: Path, cue_snippet: str) -> subprocess.CompletedProcess[str]:
    candidate = tmp_path / "candidate.cue"
    candidate.write_text(f"package schemas\n\n{cue_snippet}\n", encoding="utf-8")
    return subprocess.run(
        ["cue", "vet", "-c", str(ASSURANCE_SCHEMA), str(candidate)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def test_enforcing_policy_with_truth_label_and_graduation_passes(tmp_path: Path) -> None:
    snippet = """
    valid_enforcing: #AssurancePolicy & {
        mode: "enforcing"
        truth_label_sources: ["revert"]
        diagnostic_label_sources: ["agreement_l3_l4"]
        graduation: {
            config_hash: "sha256:abc123"
            eval_report: "docs/evals/2026-12-20.md"
            positives: 25
        }
    }
    """
    result = _vet_assurance_candidate(tmp_path, snippet)
    assert result.returncode == 0, f"expected valid enforcing policy to pass:\n{result.stderr}"


@pytest.mark.parametrize(
    ("case_id", "snippet"),
    [
        (
            "enforcing_with_only_diagnostic_labels",
            """
            bad_diag_only: #AssurancePolicy & {
                mode: "enforcing"
                truth_label_sources: []
                diagnostic_label_sources: ["agreement_l3_l4"]
                graduation: {
                    config_hash: "sha256:abc123"
                    eval_report: "docs/evals/2026-12-20.md"
                    positives: 25
                }
            }
            """,
        ),
        (
            "enforcing_diagnostic_label_in_truth_sources",
            """
            bad_diag_in_truth: #AssurancePolicy & {
                mode: "enforcing"
                truth_label_sources: ["agreement_l3_l4"]
                graduation: {
                    config_hash: "sha256:abc123"
                    eval_report: "docs/evals/2026-12-20.md"
                    positives: 25
                }
            }
            """,
        ),
        (
            "enforcing_without_graduation",
            """
            bad_no_graduation: #AssurancePolicy & {
                mode: "enforcing"
                truth_label_sources: ["revert"]
            }
            """,
        ),
        (
            "enforcing_graduation_below_n_min_positive_prs",
            """
            bad_low_positives: #AssurancePolicy & {
                mode: "enforcing"
                n_min_positive_prs: 25
                truth_label_sources: ["revert"]
                graduation: {
                    config_hash: "sha256:abc123"
                    eval_report: "docs/evals/2026-12-20.md"
                    positives: 24
                }
            }
            """,
        ),
    ],
)
def test_cue_vet_rejects_invalid_enforcing_assurance_policy(
    tmp_path: Path, case_id: str, snippet: str
) -> None:
    result = _vet_assurance_candidate(tmp_path, snippet)
    assert result.returncode != 0, (
        f"cue vet unexpectedly accepted invalid assurance policy {case_id!r}"
    )


LEGACY_DOCS_TEPS_FILES: frozenset[str] = frozenset(
    {
        "0-tau-and-overlays.md",
        "1-assurance-by-composition.md",
        "2-overlays.md",
        "3-vocabulary.md",
        "4-architecture.md",
        "5-miss-routing.md",
        "6-minimal-dependency-zone.md",
        "7-burn-downs-and-verification-structure.md",
        "8-hosts-as-desired-state.md",
        "9-event-router.md",
        "10-grammar.md",
        "11-tep-process.md",
        "346-agent-lanes.md",
    }
)


def test_no_new_files_under_docs_teps() -> None:
    teps_dir = REPO_ROOT / "docs" / "teps"
    actual = {p.relative_to(teps_dir).as_posix() for p in teps_dir.rglob("*") if p.is_file()}
    unexpected = sorted(actual - LEGACY_DOCS_TEPS_FILES)
    assert not unexpected, (
        "New files under docs/teps/ are forbidden per TEP-11 (docs/teps/11-tep-process.md): "
        f"{unexpected}. File new TEPs as canonical GitHub issues via "
        '`tau issue create e0da/tau --kind tep --title "..." --body-file <file>`.'
    )


def test_assurance_default_export_emits_advisory_and_empty_lists() -> None:
    import json

    result = subprocess.run(
        ["cue", "export", "-e", "assurance", str(ASSURANCE_SCHEMA)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    exported = json.loads(result.stdout)
    assert exported["mode"] == "advisory"
    assert exported["truth_label_sources"] == []
    assert exported["diagnostic_label_sources"] == []
    assert exported["observe_only_controllers"] == []
    assert exported["evidence_producers"] == {}


def test_overlay_unification_enforcing_passes(tmp_path: Path) -> None:
    snippet = """
    assurance: {
        mode: "enforcing"
        truth_label_sources: ["revert", "prod_bug"]
        graduation: {
            config_hash: "sha256:abc123"
            eval_report: "eval.json"
            positives: 25
        }
    }
    """
    result = _vet_assurance_candidate(tmp_path, snippet)
    assert result.returncode == 0, f"expected enforcing overlay to pass:\n{result.stderr}"


@pytest.mark.parametrize(
    ("case_id", "snippet"),
    [
        (
            "overlay_enforcing_without_truth_label_sources",
            """
            assurance: {
                mode: "enforcing"
                graduation: {
                    config_hash: "sha256:abc123"
                    eval_report: "eval.json"
                    positives: 25
                }
            }
            """,
        ),
        (
            "overlay_enforcing_without_graduation",
            """
            assurance: {
                mode: "enforcing"
                truth_label_sources: ["revert", "prod_bug"]
            }
            """,
        ),
        (
            "overlay_unknown_garbage_key",
            """
            assurance: {
                bogus_key: true
            }
            """,
        ),
    ],
)
def test_overlay_unification_invalid_enforcing_fails(
    tmp_path: Path, case_id: str, snippet: str
) -> None:
    result = _vet_assurance_candidate(tmp_path, snippet)
    assert result.returncode != 0, (
        f"cue vet unexpectedly accepted invalid enforcing overlay {case_id!r}"
    )


def test_overlay_unification_evidence_producers_passes(tmp_path: Path) -> None:
    snippet = """
    assurance: {
        evidence_producers: {
            "pytest_unit": {
                command:       "uv --directory py run pytest"
                freshness_key: "py/uv.lock"
            }
        }
    }
    """
    result = _vet_assurance_candidate(tmp_path, snippet)
    assert result.returncode == 0, f"expected evidence_producers overlay to pass:\n{result.stderr}"


def test_assurance_schema_text_matches_repo_schema() -> None:
    expected = ASSURANCE_SCHEMA.read_text(encoding="utf-8")
    actual = assurance_schema_text()
    assert actual
    assert actual == expected


def test_wheel_bundles_assurance_schema(tmp_path: Path) -> None:
    subprocess.run(
        ["uv", "build", "--wheel", "--out-dir", str(tmp_path)],
        cwd=REPO_ROOT / "py",
        check=True,
        capture_output=True,
        text=True,
    )
    wheels = list(tmp_path.glob("tau-*.whl"))
    assert len(wheels) == 1
    with zipfile.ZipFile(wheels[0]) as wheel:
        assert "tau/_schemas/assurance.cue" in wheel.namelist()
        bundled_bytes = wheel.read("tau/_schemas/assurance.cue")
    assert bundled_bytes == ASSURANCE_SCHEMA.read_bytes()
