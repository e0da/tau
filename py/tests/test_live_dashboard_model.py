"""Executable Quint formal model checks for docs/models/live-dashboard/ (e0da/tau#543)."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
_MODEL = _REPO_ROOT / "docs" / "models" / "live-dashboard" / "live_dashboard.qnt"
_DEFECTS = _REPO_ROOT / "docs" / "models" / "live-dashboard" / "live_dashboard_defects.qnt"


def _quint_cmd(*args: str) -> list[str]:
    quint_bin = shutil.which("quint")
    if quint_bin:
        return [quint_bin, *args]
    return ["mise", "exec", "--", "quint", *args]


def _samples() -> str:
    return "2000" if os.environ.get("TAU_MODEL_PROFILE") == "nightly" else "500"


def _run_quint(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        _quint_cmd(*args),
        capture_output=True,
        text=True,
        check=False,
    )


def _assert_violation(*args: str) -> None:
    result = _run_quint(
        "run",
        "--verbosity=1",
        "--max-samples=200",
        "--max-steps=10",
        *args,
    )
    combined = f"{result.stdout}\n{result.stderr}"
    assert result.returncode != 0 and "[violation]" in combined, (
        f"Expected Quint [violation] (exit={result.returncode}):\n{combined}"
    )


def test_live_dashboard_model_typechecks() -> None:
    for path in (_MODEL, _DEFECTS):
        result = _run_quint("typecheck", str(path))
        assert result.returncode == 0, f"{result.stdout}\n{result.stderr}"


def test_live_dashboard_model_invariants_hold() -> None:
    result = _run_quint(
        "run",
        "--verbosity=1",
        f"--max-samples={_samples()}",
        "--max-steps=20",
        "--main=live_dashboard",
        "--invariant=inv_all",
        str(_MODEL),
    )
    assert result.returncode == 0, f"{result.stdout}\n{result.stderr}"


@pytest.mark.parametrize(
    ("module_name", "invariant"),
    [
        ("defect_short_circuit_validation", "inv_batch_validation_and_optional_edges"),
        ("defect_optional_edge_fails_validation", "inv_batch_validation_and_optional_edges"),
        ("defect_toggle_mutates_my_order", "inv_two_channel_non_destructive"),
        ("defect_reweight_reorders_my_order", "inv_two_channel_non_destructive"),
        ("defect_answer_without_ledger", "inv_atomic_answer_and_append_only_ledger"),
        ("defect_ledger_truncation", "inv_atomic_answer_and_append_only_ledger"),
        ("defect_duplicate_folded_bug", "inv_stack_as_unit_and_folding"),
        ("defect_two_merge_points", "inv_stack_as_unit_and_folding"),
        ("defect_missing_component_551", "inv_completeness_551"),
        ("defect_missing_required_evidence_in_deck", "inv_card_policy_rules"),
        ("defect_settled_item_creates_card", "inv_card_policy_rules"),
        ("defect_forbidden_kind_in_deck", "inv_card_policy_rules"),
        ("defect_outbound_post_without_draft_yes", "inv_card_policy_rules"),
    ],
)
def test_live_dashboard_seeded_defects_fail(module_name: str, invariant: str) -> None:
    _assert_violation(
        f"--main={module_name}",
        "--step=defect_step",
        f"--invariant={invariant}",
        str(_DEFECTS),
    )
