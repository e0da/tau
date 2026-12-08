"""Executable pytest-bdd bindings for docs/specs/mutation-testing.feature."""
# pyright: reportUntypedFunctionDecorator=false, reportUnknownMemberType=false

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from tau.app.mutation import run_mutation_suite
from tau.contracts.mutation import CacheEntry, MutantSpec, MutationOptions, MutationReport
from tau.domain.mutation import generate_mutant_specs, make_cache_key, schedule_tests

REPO_ROOT = Path(__file__).resolve().parents[2]
scenarios(str(REPO_ROOT / "docs" / "specs" / "mutation-testing.feature"))


@pytest.fixture
def mut_ctx(tmp_path: Path) -> dict[str, Any]:
    return {"tmp_path": tmp_path}


@given("a pure Python source module with arithmetic, comparison, and boolean expressions")
def _pure_source(mut_ctx: dict[str, Any]) -> None:
    mut_ctx["source"] = (
        "def score(a: int, b: int, flag: bool) -> int:\n"
        "    if a <= b and flag:\n"
        "        return a + b\n"
        "    return a - b\n"
    )
    mut_ctx["before_files"] = set(mut_ctx["tmp_path"].iterdir())


@when("I generate mutants for the module in memory")
def _gen_mutants(mut_ctx: dict[str, Any]) -> None:
    mut_ctx["specs"] = generate_mutant_specs(
        mut_ctx["source"],
        module_name="sample_mod",
        filename=str(mut_ctx["tmp_path"] / "sample_mod.py"),
    )


@then("mutants are produced for each comparison, boolean, and arithmetic operator")
def _check_mutants_produced(mut_ctx: dict[str, Any]) -> None:
    specs: list[MutantSpec] = mut_ctx["specs"]
    kinds = {s.op_kind for s in specs}
    assert {"cmp", "boolop", "binop"}.issubset(kinds)


@then("no shadow files are created on disk")
def _check_no_shadow_files(mut_ctx: dict[str, Any]) -> None:
    assert set(mut_ctx["tmp_path"].iterdir()) == mut_ctx["before_files"]


@given(parsers.parse('a mutant evaluation cache entry for function "{fn}" killed by test "{tid}"'))
def _seed_cache(mut_ctx: dict[str, Any], fn: str, tid: str) -> None:
    key = make_cache_key("hash_v1", "Add->Sub", (f"{tid}:thash1",))
    mut_ctx["cache"] = {key: CacheEntry(status="killed", killed_by=tid)}
    mut_ctx["tid"] = tid


@when("I look up the cache with identical function and test AST hashes")
def _lookup_same(mut_ctx: dict[str, Any]) -> None:
    key = make_cache_key("hash_v1", "Add->Sub", (f"{mut_ctx['tid']}:thash1",))
    mut_ctx["hit"] = mut_ctx["cache"].get(key)


@then(parsers.parse('the cache returns a hit with status "{status}"'))
def _assert_cache_hit(mut_ctx: dict[str, Any], status: str) -> None:
    hit: CacheEntry | None = mut_ctx["hit"]
    assert hit is not None
    assert hit.status == status


@when("the function AST hash changes")
def _lookup_changed(mut_ctx: dict[str, Any]) -> None:
    key = make_cache_key("hash_v2", "Add->Sub", (f"{mut_ctx['tid']}:thash1",))
    mut_ctx["hit"] = mut_ctx["cache"].get(key)


@then("the cache returns a miss")
def _assert_cache_miss(mut_ctx: dict[str, Any]) -> None:
    assert mut_ctx["hit"] is None


@given("a mutant covered by a 1ms fast test and a 500ms slow test")
def _tiered_setup(mut_ctx: dict[str, Any]) -> None:
    mut_ctx["durations"] = {"test_fast": 0.001, "test_slow": 0.500}
    mut_ctx["test_ids"] = {"test_fast", "test_slow"}


@when("the fast test kills the mutant under tiered scheduling")
def _run_tiered(mut_ctx: dict[str, Any]) -> None:
    fast, slow = schedule_tests(mut_ctx["test_ids"], mut_ctx["durations"], fast_threshold_s=0.05)
    executed: list[str] = []
    status = "survived"
    for tid in fast + slow:
        executed.append(tid)
        if tid == "test_fast":
            status = "killed"
            break
    mut_ctx["executed"] = executed
    mut_ctx["status"] = status


@then(parsers.parse('the mutant is reported as "{status}"'))
def _assert_status(mut_ctx: dict[str, Any], status: str) -> None:
    assert mut_ctx["status"] == status


@then("the slow test is not executed")
def _assert_slow_skipped(mut_ctx: dict[str, Any]) -> None:
    assert "test_slow" not in mut_ctx["executed"]


@given("a small Python module with a well-tested function and an undertested branch")
def _e2e_module(mut_ctx: dict[str, Any]) -> None:
    tmp: Path = mut_ctx["tmp_path"]
    mod_path = tmp / "mini_target.py"
    mod_path.write_text(
        "def add(a: int, b: int) -> int:\n"
        "    return a + b\n\n"
        "def clamp(x: int, limit: int) -> int:\n"
        "    if x <= limit:\n"
        "        return x\n"
        "    return limit\n",
        encoding="utf-8",
    )
    test_path = tmp / "test_mini_target.py"
    test_path.write_text(
        "from mini_target import add, clamp\n\n"
        "def test_add() -> None:\n"
        "    assert add(2, 3) == 5\n\n"
        "def test_clamp_loose() -> None:\n"
        "    assert clamp(1, 10) == 1\n",
        encoding="utf-8",
    )
    mut_ctx["mod_dir"] = tmp
    mut_ctx["test_path"] = test_path


@when("I run the mutation engine on that module")
def _run_e2e(mut_ctx: dict[str, Any]) -> None:
    tmp: Path = mut_ctx["mod_dir"]
    sys.path.insert(0, str(tmp))
    try:
        mut_ctx["report"] = run_mutation_suite(
            test_path=mut_ctx["test_path"],
            target_dir=tmp,
            module_prefix="mini_target",
            options=MutationOptions(cache_path=tmp / ".mut-cache.json"),
        )
    finally:
        sys.path.remove(str(tmp))
        sys.modules.pop("mini_target", None)


@then("the report records at least 1 killed mutant and at least 1 surviving mutant")
def _assert_e2e_counts(mut_ctx: dict[str, Any]) -> None:
    report: MutationReport = mut_ctx["report"]
    assert report.killed >= 1
    assert report.survived >= 1


@then(
    "every surviving mutant includes module, line number, function name, and operator description"
)
def _assert_survivor_fields(mut_ctx: dict[str, Any]) -> None:
    report: MutationReport = mut_ctx["report"]
    assert len(report.survivors) == report.survived
    for s in report.survivors:
        assert s.spec.module_name == "mini_target"
        assert s.spec.lineno > 0
        assert s.spec.qualname
        assert "->" in s.spec.description
