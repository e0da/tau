"""Default OverlayPort: the overlay's `config/tau.toml`, the host's `host.toml` beside the
user-level config file, and that file."""

from __future__ import annotations

import tomllib
from collections.abc import Mapping, Sequence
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


def collect_overlay_pin_files(root: Path, *, include_lock_and_mise: bool = True) -> dict[str, str]:
    """Read overlay workflow, pyproject.toml, and optionally uv.lock and mise.toml files."""
    files: dict[str, str] = {}
    wf_dir = root / ".github" / "workflows"
    if wf_dir.is_dir():
        for wf in sorted(wf_dir.iterdir()):
            if wf.is_file() and wf.suffix in (".yml", ".yaml"):
                rel = wf.relative_to(root).as_posix()
                files[rel] = wf.read_text(encoding="utf-8")
    optional_files = (
        ("pyproject.toml", "uv.lock", "mise.toml") if include_lock_and_mise else ("pyproject.toml",)
    )
    for name in optional_files:
        candidate = root / name
        if candidate.is_file():
            files[name] = candidate.read_text(encoding="utf-8")
    return files


def write_overlay_files_atomically(
    base: Path,
    originals: Mapping[str, str],
    updated: Mapping[str, str],
    changed: Sequence[str],
) -> None:
    """Atomically replace each path in `changed`, rolling back prior writes on OSError."""
    replaced: list[str] = []
    staged: list[Path] = []
    try:
        for rel in changed:
            target = base / rel
            tmp = target.with_name(f".{target.name}.tmp")
            tmp.write_text(updated[rel], encoding="utf-8")
            staged.append(tmp)
            tmp.replace(target)
            staged.pop()
            replaced.append(rel)
    except OSError:
        for tmp in staged:
            tmp.unlink(missing_ok=True)
        for rel in reversed(replaced):
            target = base / rel
            rollback_tmp = target.with_name(f".{target.name}.rollback.tmp")
            rollback_tmp.write_text(originals[rel], encoding="utf-8")
            rollback_tmp.replace(target)
        raise
