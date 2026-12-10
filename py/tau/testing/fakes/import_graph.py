"""An ImportGraph held in memory."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field


@dataclass
class FakeImportGraph:
    edges: dict[str, frozenset[str]] = field(default_factory=dict[str, frozenset[str]])

    def imports(self, package: str) -> Mapping[str, frozenset[str]]:
        return {
            module: imported
            for module, imported in sorted(self.edges.items())
            if module == package or module.startswith(f"{package}.")
        }
