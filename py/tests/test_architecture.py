"""Structural architecture tests enforcing hexagonal boundaries (ADR-0003)."""

from __future__ import annotations

import ast
from pathlib import Path

TAU_ROOT = Path(__file__).resolve().parents[1] / "tau"


def _is_protocol_base(node: ast.expr) -> bool:
    if isinstance(node, ast.Name):
        return node.id == "Protocol"
    if isinstance(node, ast.Attribute):
        return node.attr == "Protocol"
    return False


def test_protocols_live_only_in_tau_contracts() -> None:
    """Every typing.Protocol subclass must be defined inside tau.contracts (ADR-0003)."""
    violations: list[str] = []
    for py_file in sorted(TAU_ROOT.rglob("*.py")):
        rel = py_file.relative_to(TAU_ROOT)
        if rel.parts[0] == "contracts":
            continue
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and any(_is_protocol_base(b) for b in node.bases):
                violations.append(f"{rel}:{node.lineno} class {node.name}(Protocol)")
    assert not violations, "Protocols defined outside tau.contracts:\n" + "\n".join(violations)
