"""The source_tree port (TEP-0010): read a package's Python sources and a checkout's text files."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Protocol


class SourceTree(Protocol):
    def sources(self, package: Path) -> Mapping[str, str]:
        """Each `.py` module under `package`, by its POSIX path relative to it. Empty when the
        directory is missing."""
        ...

    def text(self, path: Path) -> str | None:
        """One file's text, or None when it is missing."""
        ...
