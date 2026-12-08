from __future__ import annotations

import ast
import copy
import difflib
import hashlib
import re
from types import CodeType

from tau.contracts.mutation import (
    OPERATOR_VERSION,
    MutantResult,
    MutantSpec,
    MutationReport,
    SlowTestStat,
)

BINOP_SWAPS: dict[type[ast.operator], tuple[str, type[ast.operator]]] = {
    ast.Add: ("Sub", ast.Sub),
    ast.Sub: ("Add", ast.Add),
    ast.Mult: ("FloorDiv", ast.FloorDiv),
}

CMP_SWAPS: dict[type[ast.cmpop], tuple[tuple[str, type[ast.cmpop]], ...]] = {
    ast.Eq: (("NotEq", ast.NotEq),),
    ast.NotEq: (("Eq", ast.Eq),),
    ast.Lt: (("LtE", ast.LtE), ("GtE", ast.GtE)),
    ast.LtE: (("Lt", ast.Lt), ("Gt", ast.Gt)),
    ast.Gt: (("GtE", ast.GtE), ("LtE", ast.LtE)),
    ast.GtE: (("Gt", ast.Gt), ("Lt", ast.Lt)),
    ast.In: (("NotIn", ast.NotIn),),
    ast.NotIn: (("In", ast.In),),
    ast.Is: (("IsNot", ast.IsNot),),
    ast.IsNot: (("Is", ast.Is),),
}

BOOLOP_SWAPS: dict[type[ast.boolop], tuple[str, type[ast.boolop]]] = {
    ast.And: ("Or", ast.Or),
    ast.Or: ("And", ast.And),
}

METHOD_SWAPS: dict[str, str] = {
    "find": "rfind",
    "rfind": "find",
    "partition": "rpartition",
    "rpartition": "partition",
    "split": "rsplit",
    "rsplit": "split",
    "lstrip": "rstrip",
    "rstrip": "lstrip",
    "index": "rindex",
    "rindex": "index",
}

OP_FACTORY: dict[str, type[ast.AST]] = {
    "Add": ast.Add,
    "Sub": ast.Sub,
    "FloorDiv": ast.FloorDiv,
    "Eq": ast.Eq,
    "NotEq": ast.NotEq,
    "Lt": ast.Lt,
    "LtE": ast.LtE,
    "Gt": ast.Gt,
    "GtE": ast.GtE,
    "In": ast.In,
    "NotIn": ast.NotIn,
    "Is": ast.Is,
    "IsNot": ast.IsNot,
    "And": ast.And,
    "Or": ast.Or,
}


def ast_hash(node: ast.AST) -> str:
    """Whitespace- and comment-invariant SHA-256 digest of an AST node."""
    payload = ast.dump(node, include_attributes=False).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:16]


def _collect_class_units(cls: ast.ClassDef, units: dict[str, str], outside: list[str]) -> None:
    for child in cls.body:
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
            units[f"{cls.name}.{child.name}"] = ast.dump(child, include_attributes=False)
        else:
            outside.append(f"{cls.name}:{ast.dump(child, include_attributes=False)}")


def _module_unit_map(tree: ast.Module) -> tuple[dict[str, str], list[str]]:
    """Return (qualname -> ast_dump, non-unit top-level statement dumps)."""
    units: dict[str, str] = {}
    outside: list[str] = []
    for stmt in tree.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            units[stmt.name] = ast.dump(stmt, include_attributes=False)
        elif isinstance(stmt, ast.ClassDef):
            _collect_class_units(stmt, units, outside)
        else:
            outside.append(ast.dump(stmt, include_attributes=False))
    return units, outside


def plan_changed_units(before_src: str | None, after_src: str) -> set[str] | None:
    """Return changed function/method qualnames, or None if the whole module must be mutated."""
    if before_src is None:
        return None
    try:
        before_units, before_outside = _module_unit_map(ast.parse(before_src))
        after_units, after_outside = _module_unit_map(ast.parse(after_src))
    except SyntaxError:
        return None
    if before_outside != after_outside:
        return None
    return {qn for qn, dump in after_units.items() if before_units.get(qn) != dump}


def extract_imported_modules(source: str) -> set[str]:
    """Extract all imported module names from a Python source string."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return set()
    mods: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            mods.add(node.module)
    return mods


def make_cache_key(
    func_ast_hash: str,
    mutant_desc: str,
    test_hashes: tuple[str, ...],
    dep_hash: str = "none",
    operator_version: str = OPERATOR_VERSION,
) -> str:
    """Content-addressed cache key satisfying the Z3 cache soundness invariant."""
    joined_tests = ",".join(sorted(test_hashes))
    raw = f"{operator_version}|{func_ast_hash}|{mutant_desc}|{joined_tests}|{dep_hash}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def schedule_tests(
    test_ids: set[str],
    durations_s: dict[str, float],
    fast_threshold_s: float = 0.05,
) -> tuple[list[str], list[str]]:
    """Split covering tests into (fast, slow) tiers, each sorted fastest-first."""
    ordered = sorted(test_ids, key=lambda tid: durations_s.get(tid, 999.0))
    fast = [tid for tid in ordered if durations_s.get(tid, 999.0) < fast_threshold_s]
    slow = [tid for tid in ordered if durations_s.get(tid, 999.0) >= fast_threshold_s]
    return fast, slow


def _iter_function_nodes(tree: ast.AST) -> list[tuple[str, ast.FunctionDef | ast.AsyncFunctionDef]]:
    found: list[tuple[str, ast.FunctionDef | ast.AsyncFunctionDef]] = []

    def _visit(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                found.append((f"{prefix}{child.name}", child))
            elif isinstance(child, ast.ClassDef):
                _visit(child, f"{prefix}{child.name}.")

    _visit(tree, "")
    return found


def _is_cast_call(node: ast.Call) -> bool:
    if isinstance(node.func, ast.Name):
        return node.func.id == "cast"
    if isinstance(node.func, ast.Attribute):
        return node.func.attr == "cast"
    return False


def _call_mutations(node: ast.Call) -> list[tuple[str, str, str, str]]:
    result: list[tuple[str, str, str, str]] = []
    skip_first = _is_cast_call(node)
    for idx, arg in enumerate(node.args):
        if idx == 0 and skip_first:
            continue
        if isinstance(arg, ast.Starred) or (isinstance(arg, ast.Constant) and arg.value is None):
            continue
        result.append(("arg_none", f"pos:{idx}", f"arg[{idx}]->None", "argument"))
    for kw in node.keywords:
        if kw.arg is None or (isinstance(kw.value, ast.Constant) and kw.value.value is None):
            continue
        result.append(("arg_none", f"kw:{kw.arg}", f"{kw.arg}->None", "argument"))
    return result


SPLIT_MAXSPLIT_POS_ARGS = 2


def _equiv_split_attr_ids(root: ast.AST) -> set[int]:
    ids: set[int] = set()
    for node in ast.walk(root):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in ("split", "rsplit")
            and len(node.args) < SPLIT_MAXSPLIT_POS_ARGS
            and not any(kw.arg == "maxsplit" for kw in node.keywords)
        ):
            ids.add(id(node.func))
    return ids


def _node_mutations(
    node: ast.AST,
    is_docstring: bool = False,
    skip_method: bool = False,
) -> list[tuple[str, str, str, str]]:
    result: list[tuple[str, str, str, str]] = []
    if isinstance(node, ast.BinOp) and type(node.op) in BINOP_SWAPS:
        target_name, _ = BINOP_SWAPS[type(node.op)]
        result = [("binop", target_name, f"{type(node.op).__name__}->{target_name}", "arithmetic")]
    elif isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in CMP_SWAPS:
        op_name = type(node.ops[0]).__name__
        result = [
            ("cmp", name, f"{op_name}->{name}", "comparison")
            for name, _ in CMP_SWAPS[type(node.ops[0])]
        ]
    elif isinstance(node, ast.BoolOp) and type(node.op) in BOOLOP_SWAPS:
        target_name, _ = BOOLOP_SWAPS[type(node.op)]
        result = [("boolop", target_name, f"{type(node.op).__name__}->{target_name}", "boolean")]
    elif isinstance(node, ast.Constant):
        result = _constant_mutations(node, is_docstring=is_docstring)
    elif isinstance(node, ast.Call):
        result = _call_mutations(node)
    elif isinstance(node, (ast.If, ast.IfExp)) and not (
        isinstance(node.test, ast.Constant) and isinstance(node.test.value, bool)
    ):
        result = [
            ("cond_const", "True", "cond->True", "condition"),
            ("cond_const", "False", "cond->False", "condition"),
        ]
    elif isinstance(node, ast.Attribute) and node.attr in METHOD_SWAPS and not skip_method:
        target = METHOD_SWAPS[node.attr]
        result = [("method_swap", target, f"{node.attr}->{target}", "method")]
    return result


def _constant_mutations(
    node: ast.Constant,
    is_docstring: bool = False,
) -> list[tuple[str, str, str, str]]:
    if isinstance(node.value, bool):
        flipped = not node.value
        return [("bool_const", str(flipped), f"{node.value}->{flipped}", "constant")]
    if isinstance(node.value, int):
        bumped = node.value + 1
        return [("int_const", str(bumped), f"{node.value}->{bumped}", "constant")]
    if isinstance(node.value, str) and node.value and not is_docstring:
        mutated = f"XX{node.value}XX"
        return [("str_const", mutated, "str->string_mutated", "string")]
    return []


def _docstring_node_ids(root: ast.AST) -> set[int]:
    ids: set[int] = set()
    for node in ast.walk(root):
        if (
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            and node.body
            and isinstance(node.body[0], ast.Expr)
            and isinstance(node.body[0].value, ast.Constant)
            and isinstance(node.body[0].value.value, str)
        ):
            ids.add(id(node.body[0].value))
    return ids


CORE_OPERATOR_CLASSES = frozenset(
    {"arithmetic", "comparison", "boolean", "constant", "argument", "condition", "method"}
)


def _default_arg_node_ids(func_node: ast.FunctionDef | ast.AsyncFunctionDef) -> set[int]:
    ids: set[int] = set()
    defaults = [*func_node.args.defaults, *(d for d in func_node.args.kw_defaults if d is not None)]
    for default_expr in defaults:
        for child in ast.walk(default_expr):
            ids.add(id(child))
    return ids


def _first_exec_lineno(func_node: ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    for stmt in func_node.body:
        if (
            isinstance(stmt, ast.Expr)
            and isinstance(stmt.value, ast.Constant)
            and isinstance(stmt.value.value, str)
        ):
            continue
        if isinstance(stmt, ast.If):
            return getattr(stmt.test, "lineno", stmt.lineno)
        return stmt.lineno
    return func_node.lineno


_PRAGMA_RE = re.compile(r"#\s*pragma:\s*no\s+mutate(?:\s*-\s*(.*))?$", re.IGNORECASE)


def parse_no_mutate_pragmas(source: str) -> tuple[dict[int, str], list[int]]:
    """Return (valid_line_to_reason, bare_pragma_lines) for `# pragma: no mutate` comments."""
    valid: dict[int, str] = {}
    bare: list[int] = []
    for lineno, line in enumerate(source.splitlines(), start=1):
        match = _PRAGMA_RE.search(line)
        if not match:
            continue
        reason = (match.group(1) or "").strip()
        if reason:
            valid[lineno] = reason
        else:
            bare.append(lineno)
    return valid, bare


def render_mutant_diff(source: str, spec: MutantSpec) -> str:
    """Return a unified diff of the mutated function vs original."""
    orig_tree = ast.parse(source, filename=spec.filename)
    mut_tree = copy.deepcopy(orig_tree)
    orig_fn: ast.AST | None = None
    mut_fn: ast.AST | None = None
    for node in ast.walk(orig_tree):
        if (
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.lineno == spec.func_lineno
        ):
            orig_fn = node
            break
    for node in ast.walk(mut_tree):
        if (
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.lineno == spec.func_lineno
        ):
            _mutate_function_node(node, spec)
            mut_fn = node
            break
    if orig_fn is None or mut_fn is None:
        return ""
    before = ast.unparse(orig_fn).splitlines(keepends=True)
    after = ast.unparse(mut_fn).splitlines(keepends=True)
    return "".join(
        difflib.unified_diff(
            before,
            after,
            fromfile=f"{spec.module_name}:{spec.qualname} (orig)",
            tofile=f"{spec.module_name}:{spec.qualname} ({spec.description})",
        )
    )


def _specs_for_function(
    func_node: ast.FunctionDef | ast.AsyncFunctionDef,
    qualname: str,
    meta: tuple[str, str, str],
    start_id: int,
) -> list[MutantSpec]:
    module_name, filename, operators = meta
    f_hash = ast_hash(func_node)
    doc_ids = _docstring_node_ids(func_node)
    default_ids = _default_arg_node_ids(func_node)
    skip_method_ids = _equiv_split_attr_ids(func_node)
    first_lineno = _first_exec_lineno(func_node)
    specs: list[MutantSpec] = []
    next_id = start_id
    for idx, node in enumerate(ast.walk(func_node)):
        if id(node) in default_ids:
            lineno = first_lineno
        elif isinstance(node, (ast.If, ast.IfExp)):
            lineno = getattr(node.test, "lineno", func_node.lineno)
        else:
            lineno = getattr(node, "lineno", func_node.lineno)
        for op_kind, op_target, desc, op_class in _node_mutations(
            node,
            is_docstring=id(node) in doc_ids,
            skip_method=id(node) in skip_method_ids,
        ):
            if operators == "core" and op_class not in CORE_OPERATOR_CLASSES:
                continue
            specs.append(
                MutantSpec(
                    mutant_id=next_id,
                    module_name=module_name,
                    qualname=qualname,
                    filename=filename,
                    func_lineno=func_node.lineno,
                    lineno=lineno,
                    node_index=idx,
                    op_kind=op_kind,
                    op_target=op_target,
                    description=desc,
                    func_ast_hash=f_hash,
                    operator_class=op_class,
                )
            )
            next_id += 1
    return specs


def generate_mutant_specs(
    source: str,
    module_name: str,
    filename: str,
    start_id: int = 1,
    operators: str = "full",
) -> list[MutantSpec]:
    """Generate MutantSpecs purely in memory from Python source."""
    valid_pragmas, bare_pragmas = parse_no_mutate_pragmas(source)
    if bare_pragmas:
        raise ValueError(
            f"Bare '# pragma: no mutate' without '- <reason>' in {filename} at lines {bare_pragmas}"
        )
    tree = ast.parse(source, filename=filename)
    specs: list[MutantSpec] = []
    next_id = start_id
    meta = (module_name, filename, operators)
    for qualname, func_node in _iter_function_nodes(tree):
        fn_specs = [
            s
            for s in _specs_for_function(func_node, qualname, meta, next_id)
            if s.lineno not in valid_pragmas
        ]
        specs.extend(fn_specs)
        next_id += len(fn_specs)
    return specs


def _apply_arg_none(node: ast.Call, op_target: str) -> None:
    if op_target.startswith("pos:"):
        node.args[int(op_target[4:])] = ast.Constant(value=None)
    elif op_target.startswith("kw:"):
        kw_name = op_target[3:]
        for kw in node.keywords:
            if kw.arg == kw_name:
                kw.value = ast.Constant(value=None)
                return


def _apply_constant_mutation(node: ast.Constant, op_kind: str, op_target: str) -> None:
    if op_kind == "bool_const":
        node.value = op_target == "True"
    elif op_kind == "int_const":
        node.value = int(op_target)
    elif op_kind == "str_const":
        node.value = op_target


def _apply_mutation(node: ast.AST, op_kind: str, op_target: str) -> None:
    if op_kind == "binop" and isinstance(node, ast.BinOp):
        node.op = OP_FACTORY[op_target]()  # type: ignore[assignment]
    elif op_kind == "cmp" and isinstance(node, ast.Compare):
        node.ops[0] = OP_FACTORY[op_target]()  # type: ignore[assignment]
    elif op_kind == "boolop" and isinstance(node, ast.BoolOp):
        node.op = OP_FACTORY[op_target]()  # type: ignore[assignment]
    elif isinstance(node, ast.Constant):
        _apply_constant_mutation(node, op_kind, op_target)
    elif op_kind == "arg_none" and isinstance(node, ast.Call):
        _apply_arg_none(node, op_target)
    elif op_kind == "cond_const" and isinstance(node, (ast.If, ast.IfExp)):
        node.test = ast.Constant(value=(op_target == "True"))
    elif op_kind == "method_swap" and isinstance(node, ast.Attribute):
        node.attr = op_target


def _mutate_function_node(func_node: ast.AST, spec: MutantSpec) -> None:
    for idx, node in enumerate(ast.walk(func_node)):
        if idx == spec.node_index:
            _apply_mutation(node, spec.op_kind, spec.op_target)
            return


def _eval_literal_or_keep(expr: ast.AST, fallback: object) -> object:
    try:
        return ast.literal_eval(expr)
    except ValueError:
        return fallback


def _find_func_node(
    tree: ast.AST, func_lineno: int
) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.lineno == func_lineno:
            return node
    return None


def _eval_kwdefaults(
    func_node: ast.FunctionDef | ast.AsyncFunctionDef,
    orig_kwdefaults: dict[str, object] | None,
) -> dict[str, object] | None:
    if orig_kwdefaults is None:
        return None
    new_kwdefaults = dict(orig_kwdefaults)
    for arg, expr in zip(func_node.args.kwonlyargs, func_node.args.kw_defaults, strict=True):
        if expr is not None and arg.arg in new_kwdefaults:
            new_kwdefaults[arg.arg] = _eval_literal_or_keep(expr, new_kwdefaults[arg.arg])
    return new_kwdefaults


def mutated_function_defaults(
    source: str,
    spec: MutantSpec,
    orig_defaults: tuple[object, ...] | None,
    orig_kwdefaults: dict[str, object] | None,
) -> tuple[tuple[object, ...] | None, dict[str, object] | None]:
    """Return mutated (__defaults__, __kwdefaults__) for a spec, or the originals."""
    func_node = _find_func_node(ast.parse(source, filename=spec.filename), spec.func_lineno)
    if func_node is None:
        return orig_defaults, orig_kwdefaults
    _mutate_function_node(func_node, spec)
    new_defaults = orig_defaults
    if orig_defaults is not None and len(func_node.args.defaults) == len(orig_defaults):
        new_defaults = tuple(
            _eval_literal_or_keep(expr, orig)
            for expr, orig in zip(func_node.args.defaults, orig_defaults, strict=True)
        )
    return new_defaults, _eval_kwdefaults(func_node, orig_kwdefaults)


def compile_mutated_module(source: str, spec: MutantSpec) -> CodeType:
    """Apply a single MutantSpec to an AST copy and compile to a CodeType in memory."""
    tree = copy.deepcopy(ast.parse(source, filename=spec.filename))
    for func_node in ast.walk(tree):
        if (
            isinstance(func_node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and func_node.lineno == spec.func_lineno
        ):
            _mutate_function_node(func_node, spec)
            break
    ast.fix_missing_locations(tree)
    return compile(tree, spec.filename, "exec")


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = min(len(sorted_vals) - 1, round((pct / 100.0) * (len(sorted_vals) - 1)))
    return round(sorted_vals[idx], 2)


SESSION_SCOPE_MS = 500.0
MODULE_SCOPE_MS = 50.0


def rank_slow_tests(
    durations_s: dict[str, float],
    test_fixtures: dict[str, tuple[str, ...]],
    limit: int = 10,
) -> tuple[SlowTestStat, ...]:
    """Rank slowest tests descending and suggest fixture scope upgrades."""
    ordered = sorted(durations_s.items(), key=lambda kv: kv[1], reverse=True)[:limit]
    stats: list[SlowTestStat] = []
    for nodeid, dur_s in ordered:
        dur_ms = round(dur_s * 1000.0, 2)
        fixtures = test_fixtures.get(nodeid, ())
        if fixtures and dur_ms >= SESSION_SCOPE_MS:
            scope = "session"
        elif fixtures and dur_ms >= MODULE_SCOPE_MS:
            scope = "module"
        else:
            scope = "function"
        stats.append(
            SlowTestStat(
                nodeid=nodeid,
                duration_ms=dur_ms,
                fixtures=fixtures,
                suggested_scope=scope,
            )
        )
    return tuple(stats)


def summarize_results(
    results: list[MutantResult],
    duration_ms: float,
    unmutatable: tuple[str, ...] = (),
    slow_tests: tuple[SlowTestStat, ...] = (),
) -> MutationReport:
    killed = sum(1 for r in results if r.status in ("killed", "cached_killed"))
    survived = sum(1 for r in results if r.status in ("survived", "cached_survived"))
    no_cov = sum(1 for r in results if r.status == "no_coverage")
    cached = sum(1 for r in results if r.status in ("cached_killed", "cached_survived"))
    survivors = tuple(r for r in results if r.status in ("survived", "cached_survived"))
    uncovered = tuple(r for r in results if r.status == "no_coverage")
    eval_ms = sorted(r.duration_ms for r in results if r.tests_run > 0)
    return MutationReport(
        total=len(results),
        killed=killed,
        survived=survived,
        no_coverage=no_cov,
        cached=cached,
        duration_ms=round(duration_ms, 2),
        survivors=survivors,
        uncovered=uncovered,
        unmutatable=unmutatable,
        p50_ms=_percentile(eval_ms, 50.0),
        p95_ms=_percentile(eval_ms, 95.0),
        max_ms=round(eval_ms[-1], 2) if eval_ms else 0.0,
        slow_tests=slow_tests,
    )
