"""Static architecture tests forbidding ad-hoc repo-local state files and I/O (#754)."""

from __future__ import annotations

import ast
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TAU_DOMAIN_DIR = REPO_ROOT / "py" / "tau" / "domain"
TAU_APP_DIR = REPO_ROOT / "py" / "tau" / "app"
PR_REVIEW_GUIDE = REPO_ROOT / "docs" / "guides" / "pr-review.md"

# Minimal, ratcheted allowlist of existing py/tau/app/** modules that write
# generated docs, overlay pins, or PR bookkeeping files (never .tau/*.json state).
# Do not add new entries; route persisted state through adapters / central stores.
ALLOWED_APP_FILESYSTEM_WRITE_MODULES: frozenset[str] = frozenset(
    {
        "py/tau/app/docs/__init__.py",
        "py/tau/app/docs/glossary.py",
        "py/tau/app/docs/index.py",
        "py/tau/app/docs/migration.py",
        "py/tau/app/overlay/pin.py",
        "py/tau/app/pr/bookkeeping.py",
    }
)

_WRITE_CALL_NAMES: frozenset[str] = frozenset(
    {
        "write_text",
        "write_bytes",
        "NamedTemporaryFile",
    }
)
_WRITE_MODE_CHARS: frozenset[str] = frozenset({"w", "a", "x", "+"})
_PATH_CTORS: frozenset[str] = frozenset({"Path", "PurePath", "PurePosixPath", "PosixPath"})


def _docstring_constant_ids(tree: ast.AST) -> set[int]:
    """Return node ids of module/class/function docstring ast.Constant nodes."""
    ids: set[int] = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and node.body
        ):
            first = node.body[0]
            if (
                isinstance(first, ast.Expr)
                and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)
            ):
                ids.add(id(first.value))
    return ids


def _is_tau_state_string(value: str) -> bool:
    lower = value.lower()
    if ".tau" not in lower:
        return False
    return (".tau/" in lower or "/.tau" in lower) and (".json" in lower or ".jsonl" in lower)


def _call_name(node: ast.Call) -> str:
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    if isinstance(node.func, ast.Name):
        return node.func.id
    return ""


def _open_mode_arg(node: ast.Call) -> str | None:
    mode_idx = 0 if isinstance(node.func, ast.Attribute) else 1
    if len(node.args) > mode_idx:
        arg = node.args[mode_idx]
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            return arg.value
    for kw in node.keywords:
        if (
            kw.arg == "mode"
            and isinstance(kw.value, ast.Constant)
            and isinstance(kw.value.value, str)
        ):
            return kw.value.value
    return None


def _path_ctor_tau_violations(node: ast.Call, rel_path: str) -> list[str]:
    hits: list[str] = []
    for arg in node.args:
        if (
            isinstance(arg, ast.Constant)
            and isinstance(arg.value, str)
            and (arg.value.strip("/") == ".tau" or arg.value.startswith(".tau/"))
        ):
            hits.append(f"{rel_path}:{node.lineno}: Path({arg.value!r}) repo-local .tau state path")
    return hits


def find_repo_local_state_paths(source: str, rel_path: str) -> list[str]:
    """Return violations for repo-local .tau/*.json, .tau/*.jsonl, or Path('.tau') references."""
    tree = ast.parse(source, filename=rel_path)
    doc_ids = _docstring_constant_ids(tree)
    violations: list[str] = []

    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in doc_ids
            and _is_tau_state_string(node.value)
        ):
            violations.append(
                f"{rel_path}:{node.lineno}: repo-local state path literal {node.value!r}"
            )
        elif isinstance(node, ast.Call) and _call_name(node) in _PATH_CTORS:
            violations.extend(_path_ctor_tau_violations(node, rel_path))
        elif (
            isinstance(node, ast.BinOp)
            and isinstance(node.op, ast.Div)
            and isinstance(node.right, ast.Constant)
            and isinstance(node.right.value, str)
            and node.right.value.strip("/") == ".tau"
        ):
            violations.append(
                f"{rel_path}:{node.lineno}: path join with {node.right.value!r} state dir"
            )
    return violations


def find_direct_filesystem_writes(source: str, rel_path: str) -> list[str]:
    """Return violations for direct filesystem write calls."""
    tree = ast.parse(source, filename=rel_path)
    violations: list[str] = []

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = _call_name(node)
        if name in _WRITE_CALL_NAMES:
            violations.append(f"{rel_path}:{node.lineno}: direct filesystem write {name}()")
        elif name == "open":
            mode = _open_mode_arg(node)
            if mode is not None and any(ch in mode for ch in _WRITE_MODE_CHARS):
                violations.append(
                    f"{rel_path}:{node.lineno}: direct filesystem write open(mode={mode!r})"
                )
    return violations


def _iter_python_files(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*.py") if p.is_file())


# --- Synthetic unit tests for the AST boundary checkers ---


def test_detects_repo_local_tau_json_and_jsonl_paths() -> None:
    sample = """
DEFAULT_PATH = ".tau/decision-scorecard.json"
LOG_PATH = ".tau/events.jsonl"
DIR_PATH = Path(".tau")
JOINED = root / ".tau"
"""
    violations = find_repo_local_state_paths(sample, "synthetic.py")
    assert len(violations) == 4
    assert any(".tau/decision-scorecard.json" in v for v in violations)
    assert any(".tau/events.jsonl" in v for v in violations)
    assert any("Path('.tau')" in v for v in violations)
    assert any("path join" in v for v in violations)


def test_ignores_docstrings_and_non_state_strings() -> None:
    sample = '''
"""Never store state in .tau/decision-scorecard.json."""

def helper() -> str:
    """Reject .tau/state.jsonl in review."""
    return "schemas/vocabulary.cue"
'''
    assert find_repo_local_state_paths(sample, "synthetic.py") == []


def test_detects_direct_filesystem_writes() -> None:
    sample = """
import tempfile
from pathlib import Path

def bad(p: Path) -> None:
    p.write_text("x", encoding="utf-8")
    p.write_bytes(b"x")
    tempfile.NamedTemporaryFile(mode="w")
    open(p, "w", encoding="utf-8")
    open(p, mode="a", encoding="utf-8")
    p.open("x", encoding="utf-8")
"""
    violations = find_direct_filesystem_writes(sample, "synthetic.py")
    assert len(violations) == 6


def test_allows_read_only_open_and_pure_code() -> None:
    sample = """
from pathlib import Path

def ok(p: Path) -> str:
    with open(p, "r", encoding="utf-8") as fh:
        return fh.read()
"""
    assert find_direct_filesystem_writes(sample, "synthetic.py") == []


# --- Live codebase architecture boundary tests ---


def test_domain_has_no_repo_local_state_paths_or_filesystem_writes() -> None:
    violations: list[str] = []
    for path in _iter_python_files(TAU_DOMAIN_DIR):
        rel = path.relative_to(REPO_ROOT).as_posix()
        source = path.read_text(encoding="utf-8")
        violations.extend(find_repo_local_state_paths(source, rel))
        violations.extend(find_direct_filesystem_writes(source, rel))
    assert not violations, (
        "py/tau/domain/** must stay 100% zero-I/O and free of repo-local .tau state paths:\n"
        + "\n".join(violations)
    )


def test_app_has_no_repo_local_state_paths() -> None:
    violations: list[str] = []
    for path in _iter_python_files(TAU_APP_DIR):
        rel = path.relative_to(REPO_ROOT).as_posix()
        source = path.read_text(encoding="utf-8")
        violations.extend(find_repo_local_state_paths(source, rel))
    assert not violations, (
        "py/tau/app/** must not introduce ad-hoc repo-local .tau/*.json or .tau/*.jsonl state:\n"
        + "\n".join(violations)
    )


def test_app_has_no_unallowlisted_filesystem_writes() -> None:
    violations: list[str] = []
    for path in _iter_python_files(TAU_APP_DIR):
        rel = path.relative_to(REPO_ROOT).as_posix()
        if rel in ALLOWED_APP_FILESYSTEM_WRITE_MODULES:
            continue
        source = path.read_text(encoding="utf-8")
        violations.extend(find_direct_filesystem_writes(source, rel))
    assert not violations, (
        "Unallowlisted direct filesystem writes in py/tau/app/** "
        "(route persisted state through central store / adapter boundaries):\n"
        + "\n".join(violations)
    )


def test_app_filesystem_write_allowlist_has_no_stale_entries() -> None:
    stale: list[str] = []
    for rel in sorted(ALLOWED_APP_FILESYSTEM_WRITE_MODULES):
        path = REPO_ROOT / rel
        if not path.is_file():
            stale.append(f"{rel} (missing)")
            continue
        if not find_direct_filesystem_writes(path.read_text(encoding="utf-8"), rel):
            stale.append(f"{rel} (no direct filesystem writes)")
    assert not stale, (
        "Shrink ALLOWED_APP_FILESYSTEM_WRITE_MODULES — stale entries found:\n" + "\n".join(stale)
    )


# --- PR review guide governance test ---


def test_pr_review_guide_documents_model_first_and_central_state_persistence() -> None:
    text = PR_REVIEW_GUIDE.read_text(encoding="utf-8")
    assert "## Model-First & Central-State Persistence" in text
    for ref in ("#411", "#529", "#532", "#676"):
        assert ref in text, f"Expected bare GFM ref {ref} in {PR_REVIEW_GUIDE}"
    assert "schemas/" in text
    assert "Quint" in text
    assert "GLOSSARY.md" in text
    assert "schemas/vocabulary.cue" in text
    assert ".tau/*.json" in text
    assert ".tau/*.jsonl" in text
    assert "REQUEST_CHANGES" in text
