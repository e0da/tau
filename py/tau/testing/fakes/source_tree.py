"""A SourceTree held in memory."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class FakeSourceTree:
    files: dict[Path, str] = field(default_factory=dict[Path, str])

    def sources(self, package: Path) -> Mapping[str, str]:
        return {
            path.relative_to(package).as_posix(): text
            for path, text in sorted(self.files.items())
            if path.suffix == ".py" and path.is_relative_to(package)
        }

    def text(self, path: Path) -> str | None:
        return self.files.get(path)
