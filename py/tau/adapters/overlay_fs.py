"""Default OverlayPort: the overlay's `config/tau.toml`, the host's `host.toml` beside the
user-level config file, and that file."""

from __future__ import annotations

import tomllib
from collections.abc import Mapping
from pathlib import Path

from tau.adapters.config import config

CONTRIBUTION = Path("config") / "tau.toml"
HOST = "host.toml"


class FsOverlay:
    """An overlay rooted at `root`, generating `target` (tau's user-level config file)."""

    def __init__(self, root: Path, target: Path) -> None:
        self._root = root
        self._target = target

    @classmethod
    def find(cls, start: Path) -> FsOverlay | None:
        """The nearest enclosing overlay of `start`, writing tau's configured config file."""
        for candidate in (start, *start.parents):
            if (candidate / CONTRIBUTION).is_file():
                return cls(candidate, config.get("paths.config_file"))
        return None

    @property
    def root(self) -> Path:
        return self._root

    @property
    def repo(self) -> str:
        return self._root.name

    def contribution(self) -> Mapping[str, object]:
        return tomllib.loads((self._root / CONTRIBUTION).read_text(encoding="utf-8"))

    def host(self) -> Mapping[str, object]:
        path = self._target.with_name(HOST)
        return tomllib.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}

    def generated(self) -> str | None:
        return self._target.read_text(encoding="utf-8") if self._target.is_file() else None

    def write_generated(self, text: str) -> None:
        self._target.parent.mkdir(parents=True, exist_ok=True)
        self._target.write_text(text, encoding="utf-8")
