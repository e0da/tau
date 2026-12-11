"""The source_tree port's drivers and fake against its conformance suite."""

from collections.abc import Mapping
from pathlib import Path

from tau.adapters.source_tree.fs import FsSourceTree
from tau.testing.conformance.source_tree import SourceTreeConformance
from tau.testing.fakes.source_tree import FakeSourceTree


class TestFsSourceTree(SourceTreeConformance):
    def open(self, files: Mapping[str, str], root: Path) -> FsSourceTree:
        for name, text in files.items():
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_text(text, encoding="utf-8")
        return FsSourceTree()


class TestFakeSourceTree(SourceTreeConformance):
    def open(self, files: Mapping[str, str], root: Path) -> FakeSourceTree:
        return FakeSourceTree({root / name: text for name, text in files.items()})
