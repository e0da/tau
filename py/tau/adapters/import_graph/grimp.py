"""The import_graph port, built by grimp, the parser import-linter uses (TEP-0010 D6)."""

from __future__ import annotations

from collections.abc import Mapping

import grimp


class GrimpImportGraph:
    def imports(self, package: str) -> Mapping[str, frozenset[str]]:
        graph = grimp.build_graph(package, include_external_packages=True, cache_dir=None)
        return {
            module: frozenset(graph.find_modules_directly_imported_by(module))
            for module in sorted(graph.modules)
            if module == package or module.startswith(f"{package}.")
        }
