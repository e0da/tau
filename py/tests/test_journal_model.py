"""Executable Quint formal model checks for docs/models/journal/ (#393, #403)."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
_JOURNAL_MODEL = _REPO_ROOT / "docs" / "models" / "journal" / "journal.qnt"
_SEEDED_DEFECTS = _REPO_ROOT / "docs" / "models" / "journal" / "journal_seeded_defects.qnt"


def _samples() -> str:
    return "2000" if os.environ.get("TAU_MODEL_PROFILE") == "nightly" else "500"


def _run_quint(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            "bun",
            "run",
            "--bun",
            "quint",
            "run",
            "--backend=typescript",
            "--verbosity=1",
            f"--max-samples={_samples()}",
            *args,
        ],
        capture_output=True,
        text=True,
        check=False,
    )


def _assert_violation(*args: str) -> None:
    result = _run_quint(*args)
    combined = f"{result.stdout}\n{result.stderr}"
    assert result.returncode != 0 and "[violation]" in combined, (
        f"Expected Quint [violation] (exit={result.returncode}):\n{combined}"
    )


def test_journal_model_invariants_hold() -> None:
    result = _run_quint("--main=journal", "--invariant=all_invariants", str(_JOURNAL_MODEL))
    assert result.returncode == 0, f"{result.stdout}\n{result.stderr}"


def test_journal_model_success_witness_is_reachable() -> None:
    _assert_violation("--main=journal", "--invariant=witness_not_reached", str(_JOURNAL_MODEL))


@pytest.mark.parametrize(
    ("step_action", "invariant"),
    [
        ("step_defect_duplicate_capture", "inv_idempotent_capture"),
        ("step_defect_checkpoint_outruns", "inv_checkpoint_monotonic"),
        ("step_defect_missing_outbox", "inv_outbox_integrity"),
        ("step_defect_overwrite_record", "inv_pinned_verdict_reproducible"),
        ("step", "inv_visibility_buggy_filter"),
    ],
)
def test_journal_model_seeded_defects_fail(step_action: str, invariant: str) -> None:
    _assert_violation(
        "--main=journal_seeded_defects",
        f"--step={step_action}",
        f"--invariant={invariant}",
        str(_SEEDED_DEFECTS),
    )


def test_journal_model_misspelled_invariant_is_not_treated_as_violation() -> None:
    with pytest.raises(AssertionError, match=r"Expected Quint \[violation\]"):
        _assert_violation("--main=journal", "--invariant=nonexistent_inv_name", str(_JOURNAL_MODEL))
