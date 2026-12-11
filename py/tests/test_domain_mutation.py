from __future__ import annotations

from tau.domain.mutation import (
    MutationReport,
    Survivor,
    changed_domain_modules,
    find_mutants,
    parse_mutation_report,
)


def test_changed_domain_modules_filters_to_domain_python_files() -> None:
    paths = [
        "py/tau/domain/bookkeeping.py",
        "py/tau/domain/__init__.py",
        "tau/domain/coverage.py",
        "py/tau/app/pr/bookkeeping.py",
        "docs/teps/0010-grammar.md",
    ]
    assert changed_domain_modules(paths) == (
        "py/tau/domain/bookkeeping.py",
        "py/tau/domain/coverage.py",
    )


def test_find_mutants_generates_comparison_boolop_and_literal_mutants() -> None:
    source = (
        "def check(a: int, b: int, items: list[int]) -> bool:\n"
        "    if a == b and a < 10:\n"
        "        return a in items or a is None\n"
        "    return False\n"
    )
    mutants = find_mutants(source, "tau.domain.sample")
    descriptions = {(m.line, m.description) for m in mutants}
    assert (2, "`==` → `!=`") in descriptions
    assert (2, "`<` → `<=`") in descriptions
    assert (2, "`and` → `or`") in descriptions
    assert (3, "`in` → `not in`") in descriptions
    assert (3, "`is` → `is not`") in descriptions
    assert (3, "`or` → `and`") in descriptions
    assert (4, "`False` → `True`") in descriptions
    assert all(m.source != source for m in mutants)


def test_find_mutants_can_scope_to_specific_lines() -> None:
    source = (
        "@dataclass(frozen=True, slots=True)\n"
        "class Box:\n"
        "    x: int\n"
        "def f(x: int) -> bool:\n"
        "    a = x >= 1\n"
        "    return a and True\n"
    )
    assert find_mutants(source, "tau.domain.sample", lines=frozenset({1})) == ()
    mutants = find_mutants(source, "tau.domain.sample", lines=frozenset({5}))
    assert [(m.line, m.description) for m in mutants] == [(5, "`>=` → `>`")]


def test_parse_mutation_report_reads_survivors_and_base() -> None:
    data: dict[str, object] = {
        "modules": ["tau.domain.a"],
        "killed": 9,
        "total": 10,
        "survivors": [
            {"module": "tau.domain.a", "line": 42, "mutant": "`==` → `!=`"},
            "ignored",
        ],
    }
    base: dict[str, object] = {"killed": 8, "total": 10}
    assert parse_mutation_report(data, base=base) == MutationReport(
        modules=("tau.domain.a",),
        killed=9,
        total=10,
        survivors=(Survivor("tau.domain.a", 42, "`==` → `!=`"),),
        base_killed=8,
        base_total=10,
    )
    assert parse_mutation_report({}) == MutationReport((), 0, 0, ())
