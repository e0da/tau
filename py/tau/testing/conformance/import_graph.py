"""The import_graph port's conformance suite (TEP-0004): every driver and the fake pass it.

Subclass `ImportGraphConformance` with `open(package, modules)`, an import graph of an importable
package named `package` whose modules (dotted names under it) hold the given source.
"""

from __future__ import annotations

from collections.abc import Mapping

from tau.contracts.import_graph import ImportGraph


class ImportGraphConformance:
    def open(self, package: str, modules: Mapping[str, str]) -> ImportGraph:
        raise NotImplementedError

    def test_each_module_lists_its_direct_imports(self) -> None:
        graph = self.open(
            "pkgx",
            {"pkgx": "", "pkgx.a": "import pkgx.b\n", "pkgx.b": "import json\n"},
        )
        found = graph.imports("pkgx")
        assert found["pkgx.a"] == frozenset({"pkgx.b"})
        assert found["pkgx.b"] == frozenset({"json"})

    def test_only_the_named_package_is_listed(self) -> None:
        graph = self.open("pkgy", {"pkgy": "", "pkgy.a": "import json\n"})
        assert set(graph.imports("pkgy")) == {"pkgy", "pkgy.a"}
