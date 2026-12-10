"""Structural architecture tests enforcing hexagonal boundaries (ADR-0003)."""

from __future__ import annotations

import importlib
import inspect
import pkgutil
import re
from pathlib import Path

import pytest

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
    table = GLOSSARY.read_text(encoding="utf-8").split("### Verb Table", 1)[1].split("\n### ", 1)[0]
    rows = (line.split("|")[1] for line in table.splitlines() if line.startswith("| **"))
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
    """(module, name) for every public function defined in a tau.app module."""
    return tuple(
        (modinfo.name, name)
        for modinfo in pkgutil.walk_packages(tau.app.__path__, prefix=f"{tau.app.__name__}.")
        for name, obj in inspect.getmembers(
            importlib.import_module(modinfo.name), inspect.isfunction
        )
        if obj.__module__ == modinfo.name and not name.startswith("_")
    )


def test_app_walk_finds_the_actions() -> None:
    """The walk reaches nested namespaces, so the verb test cannot pass on an empty walk."""
    found = set(_public_app_functions())
    assert {("tau.app.pr", "merge"), ("tau.app.chatgpt.conversation", "export")} <= found


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="17 app/ functions predate the rule; the PR that renames them removes this marker",
)
def test_public_app_functions_are_registered_verbs() -> None:
    """Every public function defined in tau.app is named by a verb from GLOSSARY.md's Verb Table."""
    verbs = _registered_verbs()
    violations = [
        f"{module}.{name}" for module, name in _public_app_functions() if name not in verbs
    ]
    assert not violations, (
        "Public app/ functions whose names are not registered verbs:\n"
        + "\n".join(sorted(violations))
    )
