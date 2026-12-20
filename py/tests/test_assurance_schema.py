from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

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
