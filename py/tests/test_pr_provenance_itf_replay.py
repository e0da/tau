"""Behavioral ITF trace-replay driver binding models/pr_provenance/pr_provenance.qnt to Python."""

from __future__ import annotations

import copy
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
from tau.testing.itf_replay import run_quint_itf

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


@pytest.mark.parametrize("seed", [1, 7, 42, 99, 2026])
def test_pr_provenance_itf_replay_conforms_to_model_0020(seed: int) -> None:
    trace = run_quint_itf(
        MODEL_QNT,
        max_samples=5,
        max_steps=20,
        seed=seed,
    )
    assert len(trace.states) >= 2
    for state in trace.states:
        _replay_state(state)


def test_pr_provenance_itf_replay_rejects_tampered_state() -> None:
    trace = run_quint_itf(MODEL_QNT, max_samples=1, max_steps=10, seed=42)
    tampered = copy.deepcopy(trace.states[-1])
    tampered["merged"] = True
    tampered["snapshot_taken"] = False
    tampered["snapshot_heads"] = []
    tampered["snapshot_failed_checks"] = []
    tampered["reviews"] = [{"head_id": 1, "kind": "REQUEST_CHANGES", "seq": 1}]
    tampered["retained_heads"] = []

    with pytest.raises(PrProvenanceError):
        _replay_state(tampered)
