"""The import_graph port's drivers and fake against its conformance suite."""

import ast
import sys
import tempfile
from collections.abc import Iterator, Mapping
from pathlib import Path

import pytest

from tau.adapters.import_graph.grimp import GrimpImportGraph
from tau.testing.conformance.import_graph import ImportGraphConformance
from tau.testing.fakes.import_graph import FakeImportGraph


class TestGrimpImportGraph(ImportGraphConformance):
    @pytest.fixture(autouse=True)
    def _path(self) -> Iterator[None]:
        self.root = Path(tempfile.mkdtemp())
        sys.path.insert(0, str(self.root))
        yield
        sys.path.remove(str(self.root))

    def open(self, package: str, modules: Mapping[str, str]) -> GrimpImportGraph:
        for module, text in modules.items():
            parts = module.split(".")
            path = (
                self.root.joinpath(*parts, "__init__.py")
                if module == package
                else (self.root.joinpath(*parts).with_suffix(".py"))
            )
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        return GrimpImportGraph()


def _imported(text: str) -> frozenset[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Import):
            names.update(a.name for a in node.names)
    return frozenset(names)


class TestFakeImportGraph(ImportGraphConformance):
    def open(self, package: str, modules: Mapping[str, str]) -> FakeImportGraph:
        return FakeImportGraph({m: _imported(text) for m, text in modules.items()})
