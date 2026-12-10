"""Structural architecture tests enforcing hexagonal boundaries (ADR-0003)."""

from __future__ import annotations

import ast
import importlib
import inspect
import pkgutil
import re
import subprocess
from pathlib import Path

import tau
import tau.app
from tau.adapters.vocabulary import load_vocabulary

REPO_ROOT = Path(__file__).resolve().parents[2]
REGISTRY = REPO_ROOT / "schemas" / "vocabulary.cue"


def test_protocols_live_only_in_tau_contracts() -> None:
    """Every typing.Protocol subclass (checked at runtime) must live under tau.contracts."""
    violations: list[str] = []
    for modinfo in pkgutil.walk_packages(tau.__path__, prefix=f"{tau.__name__}."):
        if modinfo.name.startswith("tau.contracts.") or modinfo.name == "tau.contracts":
            continue
        mod = importlib.import_module(modinfo.name)
        for name, obj in inspect.getmembers(mod, inspect.isclass):
            if obj.__module__ == modinfo.name and getattr(obj, "_is_protocol", False):
                violations.append(f"{modinfo.name}.{name}")
    assert not violations, "Protocols defined outside tau.contracts:\n" + "\n".join(violations)


def _registered_verbs() -> frozenset[str]:
    """The verbs registered in schemas/vocabulary.cue."""
    return load_vocabulary(REGISTRY).verbs


def test_verb_registry_holds_the_standard_and_registered_verbs() -> None:
    """The loader reads the registry, so an empty or misread registry cannot pass the verb test."""
    assert {
        "get",
        "list",
        "create",
        "update",
        "delete",
        "ready",
        "merge",
        "drain",
    } <= _registered_verbs()


def _public_app_functions() -> tuple[tuple[str, str], ...]:
    """(module, name) for every public function defined in tau.app or a module beneath it."""
    modules = (
        tau.app.__name__,
        *(m.name for m in pkgutil.walk_packages(tau.app.__path__, prefix=f"{tau.app.__name__}.")),
    )
    return tuple(
        (module, name)
        for module in modules
        for name, obj in inspect.getmembers(importlib.import_module(module), inspect.isfunction)
        if obj.__module__ == module and not name.startswith("_")
    )


def test_app_walk_finds_the_actions() -> None:
    """The walk reaches nested namespaces, so the verb test cannot pass on an empty walk."""
    found = set(_public_app_functions())
    assert {("tau.app.pr", "merge"), ("tau.app.chatgpt.conversation", "export")} <= found


def test_public_app_functions_are_registered_verbs() -> None:
    """Every public function defined in tau.app is named by a verb in the vocabulary registry."""
    verbs = _registered_verbs()
    violations = {
        f"{module}.{name}" for module, name in _public_app_functions() if name not in verbs
    }
    assert violations == set(), "Public app/ functions whose names are not registered verbs:\n" + (
        "\n".join(f"  {v}" for v in sorted(violations))
    )


REPO_FOLDERS = frozenset({".config", ".github", ".vscode", "docs", "schemas"})


def _tracked(*args: str) -> list[str]:
    out = subprocess.run(
        ["git", "-C", str(REPO_ROOT), *args], capture_output=True, text=True, check=True
    ).stdout
    return out.splitlines()


def _workspaces() -> frozenset[str]:
    """The workspaces AGENTS.md names in its "runtime-native workspaces (...)" bullet."""
    text = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    listed = re.search(r"runtime-native workspaces \(([^)]*)\)", text)
    assert listed, "AGENTS.md no longer names its workspaces"
    return frozenset(re.findall(r"`([\w.-]+)/`", listed.group(1)))


def test_no_tracked_file_is_executable() -> None:
    """Programs are entrypoints in [project.scripts], never loose executables."""
    executables = [
        line.split("\t", 1)[1] for line in _tracked("ls-files", "-s") if line.startswith("100755")
    ]
    assert executables == []


def test_top_level_directories_are_workspaces_or_repo_folders() -> None:
    directories = {path.split("/", 1)[0] for path in _tracked("ls-files") if "/" in path}
    assert directories - _workspaces() - REPO_FOLDERS == set()


def _str_constants(tree: ast.Module) -> dict[str, str]:
    """Module-level `NAME = "text"` assignments."""
    return {
        target.id: node.value.value
        for node in tree.body
        if isinstance(node, ast.Assign)
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
        for target in node.targets
        if isinstance(target, ast.Name)
    }


def _prefix(call: ast.Call, constants: dict[str, str]) -> str:
    """The prefix a TypeID call names, or `?` when it is not a string constant."""
    given = [kw.value for kw in call.keywords if kw.arg == "prefix"] or call.args[:1]
    match given:
        case [ast.Constant(value=str(text))]:
            return text
        case [ast.Name(id=name)]:
            return constants.get(name, "?")
        case _:
            return "?"


def _type_id_calls() -> dict[str, str]:
    """`path:line` → the prefix, for every `TypeID(...)` call in tau."""
    found: dict[str, str] = {}
    for path in sorted((REPO_ROOT / "py" / "tau").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        constants = _str_constants(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and (
                (isinstance(node.func, ast.Name) and node.func.id == "TypeID")
                or (isinstance(node.func, ast.Attribute) and node.func.attr == "TypeID")
            ):
                found[f"{path.relative_to(REPO_ROOT)}:{node.lineno}"] = _prefix(node, constants)
    return found


def test_type_id_walk_finds_the_minted_prefixes() -> None:
    """The walk resolves constants, so the prefix test cannot pass on an empty walk."""
    assert {"member", "message"} <= set(_type_id_calls().values())


def test_every_type_id_prefix_is_a_registered_constant() -> None:
    """TEP-0003's TypeID prefix check: each `TypeID(...)` names a prefix in `id_prefixes`."""
    registered = load_vocabulary(REGISTRY).type_id_prefixes
    violations = {site: p for site, p in _type_id_calls().items() if p not in registered}
    assert violations == {}, "TypeID calls naming an unregistered or non-constant prefix"
