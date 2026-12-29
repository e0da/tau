"""Test harness and CLI argument invariants."""

import ast
import re
import shlex
import tomllib
from pathlib import Path

import pytest

PY = Path(__file__).resolve().parents[1]
REPO_ROOT = PY.parent
SLEEP_MODULES = {"asyncio", "time"}
IO_LAYERS = {"pytest.mark.integration", "pytest.mark.conformance"}
SHARED_READINESS = {"serve", "wait_for_leaf_ready"}
FORBIDDEN_TAU_TOKENS = (
    "TAU_BROKER_TOKEN",
    "TAU_BROKER_REVIEW_TOKEN",
    "TAU_PR_REVIEW_TOKEN_COMMAND",
    "review_token_command",
    "principal.reviewer_app",
)
FORBIDDEN_EX_TOKENS = (
    "TAU_BROKER_TOKEN",
    "TAU_BROKER_REVIEW_TOKEN",
    "principal.reviewer_app",
)


def test_pytest_rejects_unknown_markers() -> None:
    config = tomllib.loads((PY / "pyproject.toml").read_text())
    assert "--strict-markers" in shlex.split(config["tool"]["pytest"]["ini_options"]["addopts"])


def _flag_prefix(node: ast.AST) -> str:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value if node.value.startswith("-") else ""
    return ""


def _interpolates_flag(node: ast.AST) -> bool:
    if isinstance(node, ast.JoinedStr) and len(node.values) >= 2:
        prefix, value = node.values[:2]
        return isinstance(value, ast.FormattedValue) and bool(
            re.fullmatch(r"-[^\s=]*", _flag_prefix(prefix))
        )
    if isinstance(node, ast.BinOp):
        prefix = _flag_prefix(node.left)
        if isinstance(node.op, ast.Add):
            return bool(re.fullmatch(r"-[^\s=]*", prefix)) and not isinstance(
                node.right, ast.Constant
            )
        return isinstance(node.op, ast.Mod) and bool(re.match(r"-(?:%%|[^%\s=])*%(?!%)", prefix))
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "format"
        and bool(re.match(r"-(?:{{|[^{\s=])*{(?!{)", _flag_prefix(node.func.value)))
    )


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ('f"--{x}"', True),
        ('f"-{x}"', True),
        ('f"--no-{x}"', True),
        ('f"--with-{x}"', True),
        ('"--" + x', True),
        ('"-" + x', True),
        ('"--{}".format(x)', True),
        ('"--%s" % x', True),
        ('f"--name={x}"', False),
        ('f"--name\t{x}"', False),
        ('"--name={}".format(x)', False),
        ('"--name %s" % x', False),
        ('"--name=" + x', False),
        ('"--{{literal}}".format()', False),
        ('"--%% %s" % x', False),
        ('f"value --{x}"', False),
    ],
)
def test_flag_interpolation_patterns(source: str, expected: bool) -> None:
    assert any(_interpolates_flag(node) for node in ast.walk(ast.parse(source))) is expected


def test_no_raw_flag_interpolation() -> None:
    violations = [
        f"{path.relative_to(PY)}:{node.lineno}"
        for path in (PY / "tau").rglob("*.py")
        for node in ast.walk(ast.parse(path.read_text()))
        if isinstance(node, ast.expr) and _interpolates_flag(node)
    ]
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
    if _module_has_io_layer(tree):
        return set(ast.walk(tree))

    readiness: set[str] = SHARED_READINESS if path == PY / "tests" / "conftest.py" else set()
    exemptions: set[ast.AST] = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and (
            node.name in readiness or (node.name.startswith("test_") and _has_io_mark(node))
        ):
            exemptions.update(ast.walk(node))
        if isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            exemptions.update(_class_sleep_exemptions(node))
    return exemptions


def _class_sleep_exemptions(node: ast.ClassDef) -> set[ast.AST]:
    return {
        child
        for method in node.body
        if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef))
        and method.name.startswith("test_")
        and (_has_io_mark(node) or _has_io_mark(method))
        for child in ast.walk(method)
    }


def _has_io_mark(node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) -> bool:
    return any(ast.unparse(mark) in IO_LAYERS for mark in node.decorator_list)


def test_io_marks_exempt_only_collected_tests() -> None:
    tree = ast.parse("""
@pytest.mark.integration
def helper():
    time.sleep(1)
    @pytest.mark.integration
    def test_nested():
        time.sleep(2)

@pytest.mark.conformance
async def test_top_level():
    await asyncio.sleep(3)

@pytest.mark.integration
class TestIO:
    def helper(self):
        time.sleep(4)

    def test_method(self):
        time.sleep(5)
""")
    exemptions = _sleep_exemptions(tree, Path("test_example.py"))
    assert {ast.unparse(node) for node in exemptions if isinstance(node, ast.Call)} == {
        "asyncio.sleep(3)",
        "time.sleep(5)",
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


def _find_forbidden_fallback_violations(py_tau_root: Path) -> list[str]:
    violations: list[str] = []
    py_files = sorted(py_tau_root.rglob("*.py"))
    assert py_files
    for path in py_files:
        source = path.read_text(encoding="utf-8")
        rel = path.relative_to(py_tau_root.parent)
        for token in FORBIDDEN_TAU_TOKENS:
            if token in source:
                violations.append(f"{rel}: forbidden token {token!r}")
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Assign)
                and any(
                    isinstance(t, ast.Name) and t.id == "VALID_AUTHORITY_MODES"
                    for t in node.targets
                )
                and any(
                    isinstance(c, ast.Constant) and c.value == "legacy"
                    for c in ast.walk(node.value)
                )
            ):
                violations.append(f"{rel}:{node.lineno}: 'legacy' in VALID_AUTHORITY_MODES")
            if (
                isinstance(node, ast.AnnAssign)
                and isinstance(node.target, ast.Name)
                and node.target.id == "VALID_AUTHORITY_MODES"
                and node.value is not None
                and any(
                    isinstance(c, ast.Constant) and c.value == "legacy"
                    for c in ast.walk(node.value)
                )
            ):
                violations.append(f"{rel}:{node.lineno}: 'legacy' in VALID_AUTHORITY_MODES")
    return violations


def test_no_removed_broker_fallbacks_or_legacy_mode_in_tau() -> None:
    from tau.domain.pr_gate import VALID_AUTHORITY_MODES

    assert "legacy" not in VALID_AUTHORITY_MODES
    violations = _find_forbidden_fallback_violations(PY / "tau")
    ex_lib = REPO_ROOT / "ex" / "lib"
    ex_files = sorted(ex_lib.rglob("*.ex"))
    assert ex_files
    for path in ex_files:
        source = path.read_text(encoding="utf-8")
        rel = path.relative_to(REPO_ROOT)
        for token in FORBIDDEN_EX_TOKENS:
            if token in source:
                violations.append(f"{rel}: forbidden token {token!r}")
    assert not violations, violations
