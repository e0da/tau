"""The source_tree port's conformance suite (TEP-0004): every driver and `FakeSourceTree` must pass.

Subclass `SourceTreeConformance` with `open(files, root)`, a source tree holding `files` (POSIX
paths relative to `root`, mapped to their text).
"""

from __future__ import annotations

import tempfile
from collections.abc import Mapping
from pathlib import Path

from tau.contracts.source_tree import SourceTree


class SourceTreeConformance:
    def open(self, files: Mapping[str, str], root: Path) -> SourceTree:
        raise NotImplementedError

    def _root(self) -> Path:
        return Path(tempfile.mkdtemp())

    def test_sources_holds_each_module_by_its_relative_path(self) -> None:
        root = self._root()
        tree = self.open({"x/a.py": "A = 1\n", "x/b/c.py": "C = 2\n", "x/d.txt": "no"}, root)
        assert dict(tree.sources(root / "x")) == {"a.py": "A = 1\n", "b/c.py": "C = 2\n"}

    def test_sources_of_a_missing_package_is_empty(self) -> None:
        root = self._root()
        assert dict(self.open({}, root).sources(root / "x")) == {}

    def test_text_reads_one_file_or_none(self) -> None:
        root = self._root()
        tree = self.open({"r.json": "{}"}, root)
        assert (tree.text(root / "r.json"), tree.text(root / "s.json")) == ("{}", None)
