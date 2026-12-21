"""Test harness and CLI argument invariants."""

import ast
import shlex
import tomllib
from pathlib import Path

PY = Path(__file__).resolve().parents[1]
SLEEP_MODULES = {"asyncio", "time"}
IO_LAYERS = {"pytest.mark.integration", "pytest.mark.conformance"}
SHARED_READINESS = {"serve", "wait_for_leaf_ready"}


def test_pytest_rejects_unknown_markers() -> None:
    config = tomllib.loads((PY / "pyproject.toml").read_text())
    assert "--strict-markers" in shlex.split(config["tool"]["pytest"]["ini_options"]["addopts"])


def test_no_raw_flag_interpolation() -> None:
    violations: list[str] = []
    for path in (PY / "tau").rglob("*.py"):
        source = path.read_text()
        if not any(prefix in source for prefix in ("--{", '--"', "--'")):
            continue
        for node in ast.walk(ast.parse(source)):
            if not isinstance(node, ast.JoinedStr) or len(node.values) < 2:
                continue
            prefix, value = node.values[:2]
            if (
                isinstance(prefix, ast.Constant)
                and prefix.value == "--"
                and isinstance(value, ast.FormattedValue)
            ):
                violations.append(f"{path.relative_to(PY)}:{node.lineno}")
    assert not violations, violations


def _sleep_names(tree: ast.Module) -> set[str]:
    names = {"time.sleep", "asyncio.sleep"}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module in SLEEP_MODULES:
            names.update(a.asname or a.name for a in node.names if a.name == "sleep")
        if isinstance(node, ast.Import):
            names.update(
                f"{a.asname}.sleep" for a in node.names if a.name in SLEEP_MODULES and a.asname
            )
    return names


def _module_has_io_layer(tree: ast.Module) -> bool:
    for node in tree.body:
        if not isinstance(node, ast.Assign) or not any(
            isinstance(target, ast.Name) and target.id == "pytestmark" for target in node.targets
        ):
            continue
        marks = node.value.elts if isinstance(node.value, (ast.List, ast.Tuple)) else [node.value]
        if any(ast.unparse(mark) in IO_LAYERS for mark in marks):
            return True
    return False


def _sleep_exemptions(tree: ast.Module, path: Path) -> set[ast.AST]:
    readiness: set[str] = SHARED_READINESS if path == PY / "tests" / "conftest.py" else set()
    return {
        child
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        if node.name in readiness
        or any(ast.unparse(mark) in IO_LAYERS for mark in node.decorator_list)
        for child in ast.walk(node)
    }


def _waits_on_wall_clock(call: ast.Call) -> bool:
    delay = (
        call.args[0]
        if call.args
        else next((keyword.value for keyword in call.keywords if keyword.arg == "delay"), None)
    )
    return not (
        isinstance(delay, ast.Constant) and delay.value == 0 and not isinstance(delay.value, bool)
    )


def test_wall_clock_sleep_requires_an_io_layer() -> None:
    violations: list[str] = []
    for path in (PY / "tests").rglob("*.py"):
        source = path.read_text()
        if "sleep" not in source:
            continue
        tree = ast.parse(source)
        if _module_has_io_layer(tree):
            continue
        names = _sleep_names(tree)
        exemptions = _sleep_exemptions(tree, path)
        violations.extend(
            f"{path.relative_to(PY)}:{node.lineno}"
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and node not in exemptions
            and ast.unparse(node.func) in names
            and _waits_on_wall_clock(node)
        )
    assert not violations, violations
