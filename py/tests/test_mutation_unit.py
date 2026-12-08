from __future__ import annotations

import ast

from tau.domain.mutation import (
    ast_hash,
    extract_imported_modules,
    generate_mutant_specs,
    make_cache_key,
    plan_changed_units,
    schedule_tests,
)


def test_ast_hash_is_whitespace_invariant_and_16_chars() -> None:
    node_a = ast.parse("def f(x):\n    return x + 1\n")
    node_b = ast.parse("\n\n# comment\ndef f(x):\n    return   x + 1\n")
    h_a = ast_hash(node_a)
    h_b = ast_hash(node_b)
    assert len(h_a) == 16
    assert h_a == h_b


def test_make_cache_key_is_24_chars() -> None:
    key = make_cache_key("abc", "Add->Sub", ("t1:h1",))
    assert len(key) == 24


def test_schedule_tests_boundary_at_threshold() -> None:
    durations = {"fast": 0.049, "exact": 0.05, "slow": 0.1}
    fast, slow = schedule_tests(set(durations), durations, fast_threshold_s=0.05)
    assert fast == ["fast"]
    assert slow == ["exact", "slow"]


def test_generate_mutant_specs_starts_at_id_1() -> None:
    specs = generate_mutant_specs("def f(a, b):\n    return (a + b) == 0\n", "m", "m.py")
    assert specs[0].mutant_id == 1
    assert specs[1].mutant_id == 2


def test_plan_changed_units_narrows_to_changed_function_only() -> None:
    before = "def a(x):\n    return x + 1\n\ndef b(x):\n    return x + 2\n"
    after = "def a(x):\n    return x + 1\n\ndef b(x):\n    return x + 3\n"
    assert plan_changed_units(before, after) == {"b"}


def test_plan_changed_units_returns_none_on_module_level_change() -> None:
    before = "K = 1\ndef a(x):\n    return x + K\n"
    after = "K = 2\ndef a(x):\n    return x + K\n"
    assert plan_changed_units(before, after) is None


def test_extract_imported_modules_handles_import_and_from() -> None:
    src = "import tau.domain.docs\nfrom tau.domain.release import compute_next_version\n"
    assert extract_imported_modules(src) == {"tau.domain.docs", "tau.domain.release"}


def test_generate_mutant_specs_respects_core_vs_full_operators() -> None:
    src = 'def f(a):\n    """Doc."""\n    return f"hi {a + 1}"\n'
    full_classes = {
        s.operator_class for s in generate_mutant_specs(src, "m", "m.py", operators="full")
    }
    core_classes = {
        s.operator_class for s in generate_mutant_specs(src, "m", "m.py", operators="core")
    }
    assert "docstring" in full_classes
    assert "docstring" not in core_classes
    assert "string" not in core_classes
    assert "arithmetic" in core_classes
