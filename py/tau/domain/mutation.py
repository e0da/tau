"""Pure changed-module AST mutation operators and report parsing."""

from __future__ import annotations

import ast
import copy
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import cast

_CMP_SWAPS: dict[type[ast.cmpop], tuple[type[ast.cmpop], str]] = {
    ast.Eq: (ast.NotEq, "`==` → `!=`"),
    ast.NotEq: (ast.Eq, "`!=` → `==`"),
    ast.Lt: (ast.LtE, "`<` → `<=`"),
    ast.LtE: (ast.Lt, "`<=` → `<`"),
    ast.Gt: (ast.GtE, "`>` → `>=`"),
    ast.GtE: (ast.Gt, "`>=` → `>`"),
    ast.In: (ast.NotIn, "`in` → `not in`"),
    ast.NotIn: (ast.In, "`not in` → `in`"),
    ast.Is: (ast.IsNot, "`is` → `is not`"),
    ast.IsNot: (ast.Is, "`is not` → `is`"),
}


@dataclass(frozen=True, slots=True)
class Survivor:
    """One mutant that survived the test suite."""

    module: str
    line: int
    mutant: str


@dataclass(frozen=True, slots=True)
class Mutant:
    """One candidate AST mutation of a Python domain module."""

    module: str
    line: int
    description: str
    source: str


@dataclass(frozen=True, slots=True)
class MutationReport:
    """Mutation results for changed domain modules, with optional base comparison."""

    modules: tuple[str, ...]
    killed: int
    total: int
    survivors: tuple[Survivor, ...]
    base_killed: int | None = None
    base_total: int | None = None


def changed_domain_modules(paths: Iterable[str]) -> tuple[str, ...]:
    """Return canonical `py/tau/domain/<mod>.py` paths for changed domain modules."""
    found: set[str] = set()
    for raw in paths:
        rel = raw.removeprefix("py/")
        parts = rel.split("/")
        if (
            parts[:2] == ["tau", "domain"]
            and len(parts) == len(("tau", "domain", "mod.py"))
            and parts[2].endswith(".py")
            and parts[2] != "__init__.py"
        ):
            found.add(f"py/{rel}")
    return tuple(sorted(found))


def _apply_at(tree: ast.Module, index: int, mutate: object) -> str:
    clone = copy.deepcopy(tree)
    nodes = list(ast.walk(clone))
    target = nodes[index]
    if isinstance(target, ast.Compare) and isinstance(mutate, tuple):
        op_idx, op_cls = cast(tuple[int, type[ast.cmpop]], mutate)
        target.ops[op_idx] = op_cls()
    elif isinstance(target, ast.BoolOp) and isinstance(mutate, type):
        target.op = cast(type[ast.boolop], mutate)()
    elif isinstance(target, ast.Constant) and isinstance(mutate, bool):
        target.value = mutate
    return ast.unparse(clone) + "\n"


def _node_mutations(node: ast.AST) -> list[tuple[int, str, object]]:
    lineno = getattr(node, "lineno", 0)
    if isinstance(node, ast.Compare):
        return [
            (lineno, _CMP_SWAPS[type(op)][1], (i, _CMP_SWAPS[type(op)][0]))
            for i, op in enumerate(node.ops)
            if type(op) in _CMP_SWAPS
        ]
    if isinstance(node, ast.BoolOp):
        pair = (
            ("`and` → `or`", ast.Or) if isinstance(node.op, ast.And) else ("`or` → `and`", ast.And)
        )
        return [(lineno, pair[0], pair[1])]
    if isinstance(node, ast.Constant) and isinstance(node.value, bool):
        flipped = not node.value
        return [(lineno, f"`{node.value}` → `{flipped}`", flipped)]
    return []


def find_mutants(
    source: str, module: str, *, lines: frozenset[int] | None = None
) -> tuple[Mutant, ...]:
    """Generate high-signal AST mutants for `source`, optionally scoped to `lines`."""
    tree = ast.parse(source)
    skipped = {
        id(n)
        for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef)
        for dec in node.decorator_list
        for n in ast.walk(dec)
    }
    mutants: list[Mutant] = []
    for index, node in enumerate(ast.walk(tree)):
        if id(node) in skipped:
            continue
        for lineno, desc, spec in _node_mutations(node):
            if lines is not None and lineno not in lines:
                continue
            mutants.append(Mutant(module, lineno, desc, _apply_at(tree, index, spec)))
    mutants.sort(key=lambda m: (m.line, m.description))
    return tuple(mutants)


def _int_or_none(data: Mapping[str, object] | None, key: str) -> int | None:
    if not isinstance(data, Mapping):
        return None
    val = data.get(key)
    return val if isinstance(val, int) and not isinstance(val, bool) else None


def _parse_survivors(raw: object) -> tuple[Survivor, ...]:
    if not isinstance(raw, list):
        return ()
    out: list[Survivor] = []
    for item in cast(list[object], raw):
        if not isinstance(item, Mapping):
            continue
        rec = cast(Mapping[str, object], item)
        mod, line, mut = rec.get("module"), rec.get("line"), rec.get("mutant")
        if isinstance(mod, str) and isinstance(line, int) and isinstance(mut, str):
            out.append(Survivor(mod, line, mut))
    out.sort(key=lambda s: (s.module, s.line, s.mutant))
    return tuple(out)


def parse_mutation_report(
    data: Mapping[str, object], *, base: Mapping[str, object] | None = None
) -> MutationReport:
    """Parse a JSON mutation report (and optional base report) into `MutationReport`."""
    raw_mods = data.get("modules")
    modules = (
        tuple(m for m in cast(list[object], raw_mods) if isinstance(m, str))
        if isinstance(raw_mods, list)
        else ()
    )
    return MutationReport(
        modules=modules,
        killed=_int_or_none(data, "killed") or 0,
        total=_int_or_none(data, "total") or 0,
        survivors=_parse_survivors(data.get("survivors")),
        base_killed=_int_or_none(base, "killed"),
        base_total=_int_or_none(base, "total"),
    )
