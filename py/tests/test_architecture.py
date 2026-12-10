"""Structural architecture tests enforcing hexagonal boundaries (ADR-0003)."""

from __future__ import annotations

import importlib
import inspect
import pkgutil

import tau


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
