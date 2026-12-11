"""The import_graph port (TEP-0010): the direct imports of each module in one package."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol


class ImportGraph(Protocol):
    def imports(self, package: str) -> Mapping[str, frozenset[str]]:
        """Each module of `package`, by dotted name, and the modules it imports directly, external
        packages included by their top-level name."""
        ...
