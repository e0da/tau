from __future__ import annotations

import hashlib

from tau.domain.gate import (
    ZERO_SHA,
    build_verdict,
    canonical_sha256,
    make_d094_ref,
    parse_pre_push_ranges,
    parse_pre_push_stdin,
    verdict_allows_push,
)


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


def test_verdict_allows_push_checks_tree_and_status() -> None:
    passed = build_verdict("t1", "passed", "v1", "r1", "2026-01-01T00:00:00Z")
    failed = build_verdict("t1", "failed", "v1", "r2", "2026-01-01T00:00:00Z", counts=(1, 1))
    assert not verdict_allows_push(None, "t1")
    assert not verdict_allows_push(failed, "t1")
    assert not verdict_allows_push(passed, "t2")
    assert verdict_allows_push(passed, "t1")


def test_parse_pre_push_ranges_and_stdin() -> None:
    local_a = "a" * 40
    remote_a = "b" * 40
    local_b = "c" * 40
    stdin = "\n".join(
        [
            "",
            "only-one-token",
            f"refs/heads/del {ZERO_SHA} refs/heads/del {remote_a}",
            f"  refs/heads/main   {local_a}   refs/heads/main   {remote_a}  ",
            f"refs/heads/new {local_b} refs/heads/new {ZERO_SHA}",
            f"refs/heads/short {local_b}",
            f"refs/heads/three {local_b} refs/heads/three",
        ]
    )
    assert parse_pre_push_ranges(stdin) == [
        (local_a, remote_a),
        (local_b, None),
        (local_b, None),
        (local_b, None),
    ]
    assert parse_pre_push_stdin(stdin) == [local_a, local_b, local_b, local_b]
