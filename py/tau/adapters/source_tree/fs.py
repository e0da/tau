"""The source_tree port, read from the file system."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path


class FsSourceTree:
    def sources(self, package: Path) -> Mapping[str, str]:
        return {
            path.relative_to(package).as_posix(): path.read_text(encoding="utf-8")
            for path in sorted(package.rglob("*.py"))
        }

    def text(self, path: Path) -> str | None:
        return path.read_text(encoding="utf-8") if path.is_file() else None
