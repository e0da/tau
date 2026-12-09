from __future__ import annotations

import ast
from pathlib import Path

import pytest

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


@pytest.mark.no_mut_killer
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
        '    return (s.find("a"), s.rpartition("_"), s.split("/", 1), s.lstrip(), s.index("b"))\n'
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


def test_split_without_maxsplit_is_skipped() -> None:
    src = (
        "def f(s: str):\n"
        '    a = s.split(",")\n'
        "    b = s.rsplit()\n"
        '    c = s.split(",", 1)\n'
        '    d = s.rsplit(",", maxsplit=1)\n'
        "    return (a, b, c, d)\n"
    )
    specs = generate_mutant_specs(src, "m", "m.py", operators="core")
    method_lines = [(s.lineno, s.description) for s in specs if s.operator_class == "method"]
    assert method_lines == [(4, "split->rsplit"), (5, "rsplit->split")]


@pytest.mark.no_mut_killer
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


@pytest.mark.no_mut_killer
def test_default_arg_spec_maps_to_first_exec_body_line(tmp_path: Path) -> None:
    import sys

    from tau.app.mutation import run_mutation_suite
    from tau.contracts.mutation import MutationOptions

    src = (
        "def inc(x: int, step: int = 1) -> int:\n"
        '    """Add step."""\n'
        "    return x + step\n\n"
        "def kinc(x: int, *, step: int = 1) -> int:\n"
        "    return x + step\n"
    )
    specs = generate_mutant_specs(src, "m", "m.py", operators="core")
    default_specs = [s for s in specs if s.qualname == "inc" and s.description == "1->2"]
    assert len(default_specs) == 1
    assert default_specs[0].lineno == 3

    (tmp_path / "subject_def.py").write_text(src, encoding="utf-8")
    (tmp_path / "test_subject_def.py").write_text(
        "from subject_def import inc, kinc\n\n"
        "def test_inc() -> None:\n"
        "    assert inc(5) == 6\n"
        "    assert kinc(5) == 6\n",
        encoding="utf-8",
    )
    sys.path.insert(0, str(tmp_path))
    try:
        report = run_mutation_suite(
            test_path=tmp_path / "test_subject_def.py",
            target_dir=tmp_path,
            module_prefix="subject_def",
            options=MutationOptions(repo_root=tmp_path, operators="core"),
        )
    finally:
        sys.path.remove(str(tmp_path))
        sys.modules.pop("subject_def", None)
        sys.modules.pop("test_subject_def", None)

    assert report.no_coverage == 0
    assert report.killed == report.total


def test_plan_changed_units_handles_classes_and_whitespace() -> None:
    before = "K = 1\nclass C:\n    X = 1\n    def m(self, a):\n        return a + 1\n"
    after_method = "K = 1\nclass C:\n    X = 1\n    def m(self, a):\n        return a + 2\n"
    after_attr = "K = 1\nclass C:\n    X = 2\n    def m(self, a):\n        return a + 1\n"
    after_ws = "\n\nK = 1\n\nclass C:\n\n    X = 1\n\n    def m(self, a):\n        return a + 1\n"
    assert plan_changed_units(before, after_method) == {"C.m"}
    assert plan_changed_units(before, after_attr) is None
    assert plan_changed_units(before, after_ws) == set()
    assert plan_changed_units(None, before) is None


def test_default_arg_on_multiline_if_and_docstring_only_function() -> None:
    src = (
        "def f(a: int = 1) -> int:\n"
        "    if (\n"
        "        a > 0\n"
        "    ):\n"
        "        return 1\n"
        "    return 0\n\n"
        'def doc_only(x: int = 1) -> None:\n    """Only doc."""\n'
    )
    specs = generate_mutant_specs(src, "m", "m.py", operators="core")
    f_defaults = [s for s in specs if s.qualname == "f" and s.description == "1->2"]
    assert f_defaults[0].lineno == 3
    doc_defaults = [s for s in specs if s.qualname == "doc_only" and s.description == "1->2"]
    assert doc_defaults[0].lineno == 8


def test_class_method_and_typing_attr_cast_specs() -> None:
    src = (
        "import typing\nclass Box:\n    def unwrap(self, x):\n        return typing.cast(int, x)\n"
    )
    specs = generate_mutant_specs(src, "m", "m.py", operators="core")
    assert all(s.qualname == "Box.unwrap" for s in specs)
    assert [s.description for s in specs] == ["arg[1]->None"]


def test_compile_mutated_module_applies_bool_kwarg_and_method_mutations() -> None:
    from tau.domain.mutation import compile_mutated_module

    src = (
        "def _f(a, k=0):\n"
        "    return (a, k)\n\n"
        "def run(x):\n"
        "    flag = True\n"
        "    res = _f(x, k=1)\n"
        '    return (flag, res, "a_b_c".rpartition("_")[0])\n'
    )
    specs = generate_mutant_specs(src, "m", "m.py", operators="full")
    wanted = {"True->False", "k->None", "rpartition->partition", "str->string_mutated"}
    run_specs = [s for s in specs if s.qualname == "run" and s.description in wanted]
    results: dict[str, object] = {}
    for spec in run_specs:
        ns: dict[str, object] = {}
        exec(compile_mutated_module(src, spec), ns)  # noqa: S102
        fn = ns["run"]
        assert callable(fn)
        results[spec.description] = fn(5)
    assert results["True->False"] == (False, (5, 1), "a_b")
    assert results["k->None"] == (True, (5, None), "a_b")
    assert results["rpartition->partition"] == (True, (5, 1), "a")
    assert results["str->string_mutated"] != (True, (5, 1), "a_b")


@pytest.mark.no_mut_killer
def test_static_import_pruning_skips_unrelated_and_keeps_dynamic_and_conftest(
    tmp_path: Path,
) -> None:
    import sys

    from tau.app.mutation import run_mutation_suite
    from tau.contracts.mutation import MutationOptions

    (tmp_path / "subject_a.py").write_text("def add(x: int) -> int:\n    return x + 1\n")
    (tmp_path / "subject_b.py").write_text("def mul(x: int) -> int:\n    return x * 2\n")
    marker = tmp_path / "unrelated_ran.txt"
    (tmp_path / "test_unrelated.py").write_text(
        "from pathlib import Path\n"
        "from subject_b import mul\n\n"
        "def test_b() -> None:\n"
        f"    Path({str(marker)!r}).write_text('ran')\n"
        "    assert mul(3) == 6\n"
    )
    (tmp_path / "test_dynamic.py").write_text(
        "import importlib\n\n"
        "def test_dyn() -> None:\n"
        '    mod = importlib.import_module("subject_a")\n'
        "    assert mod.add(2) == 3\n"
    )
    sys.path.insert(0, str(tmp_path))
    try:
        report = run_mutation_suite(
            test_path=tmp_path,
            target_dir=tmp_path,
            module_prefix="subject_a",
            options=MutationOptions(repo_root=tmp_path, operators="core"),
        )
    finally:
        sys.path.remove(str(tmp_path))
        for m in ("subject_a", "subject_b", "test_unrelated", "test_dynamic"):
            sys.modules.pop(m, None)

    assert not marker.exists()
    assert report.killed == report.total and report.total >= 2


@pytest.mark.no_mut_killer
def test_nonliteral_default_arg_is_evaled_and_killed(tmp_path: Path) -> None:
    import sys

    from tau.app.mutation import run_mutation_suite
    from tau.contracts.mutation import MutationOptions

    (tmp_path / "subject_nonlit.py").write_text(
        'def get_a(d=dict(a=1)) -> int:\n    return d["a"]\n',
        encoding="utf-8",
    )
    (tmp_path / "test_subject_nonlit.py").write_text(
        "from subject_nonlit import get_a\n\ndef test_get_a() -> None:\n    assert get_a() == 1\n",
        encoding="utf-8",
    )
    sys.path.insert(0, str(tmp_path))
    try:
        report = run_mutation_suite(
            test_path=tmp_path / "test_subject_nonlit.py",
            target_dir=tmp_path,
            module_prefix="subject_nonlit",
            options=MutationOptions(repo_root=tmp_path, operators="core"),
        )
    finally:
        sys.path.remove(str(tmp_path))
        sys.modules.pop("subject_nonlit", None)
        sys.modules.pop("test_subject_nonlit", None)

    assert report.no_coverage == 0
    assert report.survived == 0
    assert report.killed >= 1
