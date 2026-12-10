"""The layout checks of TEP-0004 "The check", read from one package directory.

The rules live in `tau.domain.architecture`; this reads the package's sources for them.
"""

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from tau.domain.architecture import camel, type_names
from tau.domain.architecture import problems as _problems

__all__ = ["camel", "problems", "type_names"]


def problems(registry: Mapping[str, Any], package: Path) -> list[str]:
    """Every layout problem in one package directory, against the exported registry."""
    sources = {
        path.relative_to(package).as_posix(): path.read_text(encoding="utf-8")
        for path in package.rglob("*.py")
    }
    return _problems(registry, sources)
