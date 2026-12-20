"""Behavioral ITF trace-replay driver binding models/pr_provenance/pr_provenance.qnt to Python."""

from __future__ import annotations

import copy
import subprocess
from pathlib import Path
from typing import Any, cast

import pytest

from tau.domain.pr_provenance import (
    PrCheckRun,
    PrFixClaim,
    PrProvenanceError,
    PrReviewRecord,
    ReviewKind,
    build_pr_snapshot,
    validate_provenance_invariants,
)
from tau.testing.itf_replay import ItfTrace, load_itf_trace, run_quint_itf

REPO_ROOT = Path(__file__).resolve().parents[2]
MODEL_QNT = REPO_ROOT / "models" / "pr_provenance" / "pr_provenance.qnt"


def _head_label(head_id: int) -> str:
    return f"h{head_id}"


def _replay_state(state: dict[str, Any]) -> None:
    head_id = int(state["head_id"])
    heads = tuple(_head_label(h) for h in range(1, head_id + 1))

    raw_checks = cast(dict[int, dict[str, Any]], state["checks"])
    checks: list[PrCheckRun] = []
    for h_int, check_res in sorted(raw_checks.items()):
        h_label = _head_label(int(h_int))
        failed_names = sorted(str(n) for n in check_res["failed_names"])
        if failed_names:
            for name in failed_names:
                checks.append(PrCheckRun(head=h_label, name=name, passed=False))
        else:
            checks.append(PrCheckRun(head=h_label, name="all_checks", passed=True))

    reviews = tuple(
        PrReviewRecord(
            head=_head_label(int(r["head_id"])),
            kind=cast(ReviewKind, str(r["kind"])),
            seq=int(r["seq"]),
        )
        for r in cast(list[dict[str, Any]], state["reviews"])
    )

    fix_claims = tuple(
        PrFixClaim(
            target_head=_head_label(int(c["target_head"])),
            claim_head=_head_label(int(c["claim_head"])),
        )
        for c in cast(list[dict[str, Any]], state["fix_claims"])
    )

    retained_heads = frozenset(_head_label(int(h)) for h in state["retained_heads"])
    merged = bool(state["merged"])
    snapshot_taken = bool(state["snapshot_taken"])
    snapshot_heads = frozenset(_head_label(int(h)) for h in state["snapshot_heads"])
    snapshot_failed_checks = frozenset(str(n) for n in state["snapshot_failed_checks"])

    reviewed_heads, failed_checks = validate_provenance_invariants(
        heads=heads,
        checks=checks,
        reviews=reviews,
        fix_claims=fix_claims,
        retained_heads=retained_heads,
        merged=merged,
        snapshot_taken=snapshot_taken,
        snapshot_heads=snapshot_heads,
        snapshot_failed_checks=snapshot_failed_checks,
    )

    snapshot = build_pr_snapshot(
        repo="e0da/tau",
        pr_number=637,
        heads=heads,
        checks=checks,
        reviews=reviews,
        fix_claims=fix_claims,
        retained_heads=retained_heads,
        merged=merged,
        captured_at="2026-12-20T00:00:00Z" if snapshot_taken else "",
    )
    assert snapshot.reviewed_heads == reviewed_heads
    assert snapshot.failed_check_names == failed_checks
    assert snapshot.merged is merged


def _run_witness_trace(tmp_path: Path, invariant: str, *, seed: int = 42) -> ItfTrace:
    out_itf = tmp_path / "witness.itf.json"
    result = subprocess.run(
        [
            "quint",
            "run",
            "--backend=rust",
            f"--invariant={invariant}",
            "--max-samples=200",
            "--max-steps=30",
            f"--seed={seed}",
            f"--out-itf={out_itf}",
            str(MODEL_QNT),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1 and out_itf.is_file(), (
        f"Expected witness violation for {invariant!r}, got exit={result.returncode}:\n"
        f"{result.stdout}\n{result.stderr}"
    )
    return load_itf_trace(out_itf)


def test_pr_provenance_itf_replay_conforms_to_model_0020(tmp_path: Path) -> None:
    saw_reviews = False
    saw_fix_claims = False
    saw_snapshot_taken = False
    saw_merged = False

    traces = [
        run_quint_itf(
            MODEL_QNT,
            max_samples=20,
            max_steps=30,
            seed=seed,
        )
        for seed in (1, 7, 42, 99, 2026)
    ]
    traces.append(_run_witness_trace(tmp_path, "not(merged)", seed=42))

    for trace in traces:
        assert len(trace.states) >= 2
        for state in trace.states:
            _replay_state(state)
            if state["reviews"]:
                saw_reviews = True
            if state["fix_claims"]:
                saw_fix_claims = True
            if state["snapshot_taken"]:
                saw_snapshot_taken = True
            if state["merged"]:
                saw_merged = True

    assert saw_reviews, "Quint ITF traces never exercised reviews"
    assert saw_fix_claims, "Quint ITF traces never exercised fix_claims"
    assert saw_snapshot_taken, "Quint ITF traces never exercised snapshot_taken"
    assert saw_merged, "Quint ITF traces never exercised merged state"


def _base_valid_state() -> dict[str, Any]:
    trace = run_quint_itf(MODEL_QNT, max_samples=1, max_steps=10, seed=42)
    return copy.deepcopy(trace.states[0])


def test_itf_replay_rejects_inv_snapshot_complete_at_merge() -> None:
    tampered = _base_valid_state()
    tampered["head_id"] = 1
    tampered["reviews"] = [{"head_id": 1, "kind": "APPROVE", "seq": 1}]
    tampered["retained_heads"] = [1]
    tampered["merged"] = True
    tampered["snapshot_taken"] = False
    tampered["snapshot_heads"] = []
    tampered["snapshot_failed_checks"] = []

    with pytest.raises(PrProvenanceError, match="inv_snapshot_complete_at_merge"):
        _replay_state(tampered)


def test_itf_replay_rejects_inv_approve_after_request_changes() -> None:
    tampered = _base_valid_state()
    tampered["head_id"] = 2
    tampered["reviews"] = [
        {"head_id": 1, "kind": "REQUEST_CHANGES", "seq": 1},
        {"head_id": 1, "kind": "APPROVE", "seq": 2},
    ]
    tampered["retained_heads"] = [1, 2]
    tampered["merged"] = False

    with pytest.raises(PrProvenanceError, match="inv_approve_after_request_changes"):
        _replay_state(tampered)


def test_itf_replay_rejects_inv_fix_claim_cites_later_head() -> None:
    tampered = _base_valid_state()
    tampered["head_id"] = 2
    tampered["fix_claims"] = [{"target_head": 2, "claim_head": 1}]
    tampered["merged"] = False

    with pytest.raises(PrProvenanceError, match="inv_fix_claim_cites_later_head"):
        _replay_state(tampered)


def test_itf_replay_rejects_inv_reviewed_heads_retained() -> None:
    tampered = _base_valid_state()
    tampered["head_id"] = 1
    tampered["reviews"] = [{"head_id": 1, "kind": "APPROVE", "seq": 1}]
    tampered["retained_heads"] = []
    tampered["merged"] = True
    tampered["snapshot_taken"] = True
    tampered["snapshot_heads"] = [1]
    tampered["snapshot_failed_checks"] = []

    with pytest.raises(PrProvenanceError, match="inv_reviewed_heads_retained"):
        _replay_state(tampered)
