"""Structural architecture tests enforcing hexagonal boundaries (ADR-0003)."""

from __future__ import annotations

import importlib
import inspect
import pkgutil
import re
import subprocess
from pathlib import Path

import tau
import tau.app

GLOSSARY = Path(__file__).resolve().parents[2] / "GLOSSARY.md"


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
    """The verbs named in the first column of GLOSSARY.md's Verb Table."""
    table = GLOSSARY.read_text(encoding="utf-8").split("### Verb Table", 1)[1].split("\n#", 1)[0]
    rows = (line.split("|")[1] for line in table.splitlines() if line.startswith("|"))
    return frozenset(verb for cell in rows for verb in re.findall(r"`(\w+)`", cell))


def test_verb_table_registers_the_standard_and_registered_verbs() -> None:
    """The parser reads the table, so an empty or misread table cannot pass the verb test."""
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


# The rename PR empties this set. Until then the test fails on any name added to it or
# left in it after a rename, as import-linter's unmatched_ignore_imports_alerting does.
PREDATING_NON_VERBS = frozenset(
    {
        "tau.app.bus.me",
        "tau.app.bus.set_state",
        "tau.app.bus.settings",
        "tau.app.bus.subscribe",
        "tau.app.bus.subscriptions",
        "tau.app.bus.unsubscribe",
        "tau.app.chatgpt.conversation.bundle",
        "tau.app.chatgpt.conversation.export_with_evaluator",
        "tau.app.ci.emit",
        "tau.app.ci.stats",
        "tau.app.docs.index",
        "tau.app.mail.hook",
        "tau.app.pr.merge_stack_guarded",
        "tau.app.pr.ready_pr_guarded",
        "tau.app.release.formula",
        "tau.app.repo.find_root",
    }
)


def test_public_app_functions_are_registered_verbs() -> None:
    """Every public function defined in tau.app is named by a verb from GLOSSARY.md's Verb Table."""
    verbs = _registered_verbs()
    violations = {
        f"{module}.{name}" for module, name in _public_app_functions() if name not in verbs
    }
    assert violations == PREDATING_NON_VERBS, (
        "Public app/ functions whose names are not registered verbs:\n"
        + "\n".join(f"  new: {v}" for v in sorted(violations - PREDATING_NON_VERBS))
        + "\n"
        + "\n".join(
            f"  renamed, drop from PREDATING_NON_VERBS: {v}"
            for v in sorted(PREDATING_NON_VERBS - violations)
        )
    )


REPO_ROOT = Path(__file__).resolve().parents[2]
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
