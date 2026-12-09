from __future__ import annotations

import ast
from pathlib import Path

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
    assert "docstring" not in full_classes
    assert "string" in full_classes
    assert "docstring" not in core_classes
    assert "string" not in core_classes
    assert "arithmetic" in core_classes


def test_mutant_runs_only_covering_tests(tmp_path: Path) -> None:
    """A mutant must execute only tests that covered its line, never unrelated tests."""
    import sys

    from tau.app.mutation import run_mutation_suite
    from tau.contracts.mutation import MutationOptions

    (tmp_path / "subject.py").write_text(
        "def covered(x: int) -> int:\n    return x + 1\n\n"
        "def other(x: int) -> int:\n    return x * 2\n",
        encoding="utf-8",
    )
    counter = tmp_path / "unrelated_runs.txt"
    (tmp_path / "test_subject.py").write_text(
        "from pathlib import Path\n"
        "from subject import covered, other\n\n"
        "def test_covered() -> None:\n"
        "    assert covered(2) == 3\n\n"
        "def test_unrelated() -> None:\n"
        f"    p = Path({str(counter)!r})\n"
        "    p.write_text(str(int(p.read_text()) + 1 if p.exists() else 1))\n"
        "    assert other(3) == 6\n",
        encoding="utf-8",
    )
    sys.path.insert(0, str(tmp_path))
    try:
        report = run_mutation_suite(
            test_path=tmp_path / "test_subject.py",
            target_dir=tmp_path,
            module_prefix="subject",
            options=MutationOptions(repo_root=tmp_path),
        )
    finally:
        sys.path.remove(str(tmp_path))
        sys.modules.pop("subject", None)
        sys.modules.pop("test_subject", None)

    assert report.killed == report.total and report.total >= 2
    # 1 baseline + 2 mutants of `other` (*->/, 2->3); 0 runs from `covered`'s 2 mutants.
    assert int(counter.read_text()) == 3


def test_generate_mutant_specs_skips_docstrings() -> None:
    src = 'def f(x: int) -> int:\n    """Return x plus one."""\n    return x + 1\n'
    specs = generate_mutant_specs(src, "m", "m.py", operators="full")
    assert len(specs) == 2
    assert all(s.lineno != 2 for s in specs)


def test_generate_mutant_specs_skips_nested_docstrings() -> None:
    src = (
        "def outer(x: int) -> int:\n"
        '    """Outer doc."""\n'
        "    def inner(y: int) -> int:\n"
        '        """Inner doc."""\n'
        "        return y + 1\n"
        "    async def ainner(z: int) -> int:\n"
        '        """Async inner doc."""\n'
        "        return z + 1\n"
        "    class Local:\n"
        '        """Local class doc."""\n'
        "        def m(self) -> int:\n"
        '            """Method doc."""\n'
        "            return 1\n"
        "    return inner(x)\n"
    )
    specs = generate_mutant_specs(src, "m", "m.py", operators="full")
    doc_lines = {2, 4, 7, 10, 12}
    assert specs
    assert {s.lineno for s in specs}.isdisjoint(doc_lines)


def test_generate_mutant_specs_arg_none_skips_typing_cast_first_arg() -> None:
    src = (
        "from typing import cast\n"
        "def f(a, b):\n"
        "    x = cast(int, a)\n"
        "    return g(x, key=b, skip=None)\n"
    )
    specs = generate_mutant_specs(src, "m", "m.py", operators="core")
    arg_descs = [s.description for s in specs if s.operator_class == "argument"]
    assert "arg[0]->None" in arg_descs
    assert "arg[1]->None" in arg_descs
    assert "key->None" in arg_descs
    assert "skip->None" not in arg_descs
    cast_arg0 = [s for s in specs if s.lineno == 3 and s.description == "arg[0]->None"]
    assert not cast_arg0


def test_generate_mutant_specs_condition_forced_true_and_false() -> None:
    src = "def f(a, b):\n    if a:\n        return 1 if b else 2\n    return 0\n"
    specs = generate_mutant_specs(src, "m", "m.py", operators="core")
    cond_specs = [(s.lineno, s.description) for s in specs if s.operator_class == "condition"]
    assert (2, "cond->True") in cond_specs
    assert (2, "cond->False") in cond_specs
    assert (3, "cond->True") in cond_specs
    assert (3, "cond->False") in cond_specs


def test_generate_mutant_specs_method_swaps() -> None:
    src = (
        "def f(s: str):\n"
        '    return (s.find("a"), s.rpartition("_"), s.split("/"), s.lstrip(), s.index("b"))\n'
    )
    specs = generate_mutant_specs(src, "m", "m.py", operators="core")
    method_descs = {s.description for s in specs if s.operator_class == "method"}
    assert method_descs == {
        "find->rfind",
        "rpartition->partition",
        "split->rsplit",
        "lstrip->rstrip",
        "index->rindex",
    }


def test_seeded_survivors_detected_for_new_operator_classes(tmp_path: Path) -> None:
    import sys

    from tau.app.mutation import run_mutation_suite
    from tau.contracts.mutation import MutationOptions

    (tmp_path / "subject_ops.py").write_text(
        "def _helper(x):\n"
        "    return 0 if x is None else 0\n\n"
        "def use_arg(a):\n"
        "    return _helper(a)\n\n"
        "def pick_branch(flag):\n"
        "    return 'ok' if flag else 'no'\n\n"
        "def split_last(s):\n"
        '    return s.rpartition("_")[0]\n',
        encoding="utf-8",
    )
    (tmp_path / "test_subject_ops.py").write_text(
        "from subject_ops import pick_branch, split_last, use_arg\n\n"
        "def test_weak() -> None:\n"
        "    assert use_arg(42) == 0\n"
        "    assert pick_branch(True) == 'ok'\n"
        '    assert split_last("a_b") == "a"\n',
        encoding="utf-8",
    )
    sys.path.insert(0, str(tmp_path))
    try:
        report = run_mutation_suite(
            test_path=tmp_path / "test_subject_ops.py",
            target_dir=tmp_path,
            module_prefix="subject_ops",
            options=MutationOptions(repo_root=tmp_path, operators="core"),
        )
    finally:
        sys.path.remove(str(tmp_path))
        sys.modules.pop("subject_ops", None)
        sys.modules.pop("test_subject_ops", None)

    survivor_descs = {s.spec.description for s in report.survivors}
    assert "arg[0]->None" in survivor_descs
    assert "cond->True" in survivor_descs
    assert "rpartition->partition" in survivor_descs


def test_multiline_if_spec_uses_test_lineno() -> None:
    src = (
        "def f(a: int, b: int) -> int:\n"
        "    if (\n"
        "        a > 0\n"
        "        and b > 0\n"
        "    ):\n"
        "        return 1\n"
        "    return 0\n"
    )
    specs = generate_mutant_specs(src, "m", "m.py", operators="core")
    cond_lines = {s.lineno for s in specs if s.operator_class == "condition"}
    assert cond_lines == {3}
