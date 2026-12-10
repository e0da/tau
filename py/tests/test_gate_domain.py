"""Pure gate and mutation-planner rules: verdict identity, pre-push parsing, unit planning."""

from __future__ import annotations

import hashlib

from tau.domain.gate import build_verdict, canonical_sha256
from tau.domain.mutation import compile_mutated_module, generate_mutant_specs, plan_changed_units

A = "a" * 40


def test_canonical_sha256_hashes_sorted_compact_json() -> None:
    expected = hashlib.sha256(b'{"a":"x","b":1}').hexdigest()
    assert canonical_sha256({"b": 1, "a": "x"}) == f"sha256:{expected}"


def test_verdict_refs_name_and_hash_the_run_tree_and_engine() -> None:
    verdict = build_verdict(A, "passed", "1.2", "run_x", "2026-12-09T00:00:00Z", counts=(3, 0))
    summary = {"tree_sha": A, "status": "passed", "killed": 3, "survived": 0}
    assert verdict.run.id == "run_x"
    assert verdict.run.sha == canonical_sha256(summary)
    assert (verdict.tree.id, verdict.tree.sha) == (f"tree_{A}", canonical_sha256(A))
    assert (verdict.engine.id, verdict.engine.sha) == ("tau_mut_1.2", canonical_sha256("1.2"))


def test_verdict_counts_default_to_zero() -> None:
    verdict = build_verdict(A, "failed", "1", "r", "t")
    assert (verdict.killed, verdict.survived) == (0, 0)


def test_moving_a_top_level_statement_down_changes_no_unit() -> None:
    before = "X = 1\n\n\ndef f() -> int:\n    return X\n"
    after = "\n\nX = 1\n\n\ndef f() -> int:\n    return X\n"
    assert plan_changed_units(before, after) == set()


def test_and_mutant_is_a_core_boolean_mutation_that_becomes_or() -> None:
    source = "def both(a: bool, b: bool) -> bool:\n    return a and b\n"
    specs = generate_mutant_specs(source, "m", "m.py", operators="core")
    (spec,) = [s for s in specs if s.description == "And->Or"]
    namespace: dict[str, object] = {}
    exec(compile_mutated_module(source, spec), namespace)  # noqa: S102
    both = namespace["both"]
    assert callable(both)
    assert both(True, False) is True


def _run_mutant(source: str, name: str, description: str) -> object:
    specs = generate_mutant_specs(source, "m", "m.py")
    (spec,) = [s for s in specs if s.description == description]
    namespace: dict[str, object] = {}
    exec(compile_mutated_module(source, spec), namespace)  # noqa: S102
    fn = namespace[name]
    assert callable(fn)
    return fn()


def test_int_and_str_constant_mutants_change_the_returned_value() -> None:
    specs = generate_mutant_specs("def n() -> int:\n    return 7\n", "m", "m.py")
    int_desc = next(s.description for s in specs if s.op_kind == "int_const")
    assert _run_mutant("def n() -> int:\n    return 7\n", "n", int_desc) != 7
    source = 'def s() -> str:\n    return "a"\n'
    str_desc = next(
        s.description
        for s in generate_mutant_specs(source, "m", "m.py")
        if s.op_kind == "str_const"
    )
    assert _run_mutant(source, "s", str_desc) != "a"
