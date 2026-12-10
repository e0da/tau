from __future__ import annotations

import hashlib

from tau.domain.gate import build_verdict, canonical_sha256, make_d094_ref


def test_canonical_sha256_is_sorted_compact_json() -> None:
    expected = "sha256:" + hashlib.sha256(b'{"a":1,"b":2}').hexdigest()
    assert canonical_sha256({"b": 2, "a": 1}) == expected
    assert canonical_sha256({"a": 1, "b": 2}) == expected
    assert canonical_sha256({"a": 1, "b": 2}) != canonical_sha256(None)


def test_make_d094_ref_sets_all_fields() -> None:
    ref = make_d094_ref("run-1", {"k": "v"}, "2026-01-01T00:00:00Z")
    assert ref.id == "run-1"
    assert ref.sha == canonical_sha256({"k": "v"})
    assert ref.at == "2026-01-01T00:00:00Z"


def test_build_verdict_populates_all_refs_and_counts() -> None:
    verdict = build_verdict(
        tree_sha="abc123",
        status="passed",
        engine_version="v2",
        run_id="run-9",
        at_utc="2026-01-01T00:00:00Z",
        counts=(7, 0),
    )
    expected_summary = {"tree_sha": "abc123", "status": "passed", "killed": 7, "survived": 0}
    assert verdict.tree_sha == "abc123"
    assert verdict.status == "passed"
    assert verdict.killed == 7
    assert verdict.survived == 0
    assert verdict.run.id == "run-9"
    assert verdict.run.sha == canonical_sha256(expected_summary)
    assert verdict.run.at == "2026-01-01T00:00:00Z"
    assert verdict.tree.id == "tree_abc123"
    assert verdict.tree.sha == canonical_sha256("abc123")
    assert verdict.tree.at == "2026-01-01T00:00:00Z"
    assert verdict.engine.id == "tau_mut_v2"
    assert verdict.engine.sha == canonical_sha256("v2")
    assert verdict.engine.at == "2026-01-01T00:00:00Z"
