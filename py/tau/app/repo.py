"""Repository root discovery (`repo.find_root`)."""

from __future__ import annotations

from pathlib import Path


def find_root(start: Path | None = None) -> Path:
    """Locate the tau monorepo root containing mise.toml and schemas/."""
    origin = start if start is not None else Path.cwd()
    for candidate in (origin, *origin.parents):
        if (candidate / "mise.toml").is_file() and (candidate / "schemas").is_dir():
            return candidate
    raise FileNotFoundError(f"Could not locate tau repo root from {origin}")
