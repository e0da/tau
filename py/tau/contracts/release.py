"""Typed contracts and outbound ports for release planning, formula rendering, and building."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol


class ReleaseGit(Protocol):
    """Port for reading package-scoped tags and commit records from git."""

    def latest_package_tag(
        self, root: Path, package: str, *, exclude_tag: str | None = None
    ) -> tuple[str, str] | None: ...

    def commits_since(
        self, root: Path, since_tag: str | None, package_path: str
    ) -> list[tuple[str, str]]: ...


class ReleaseBuild(Protocol):
    """Port for loading release metadata/templates and building release artifacts."""

    def load_pyproject_scripts(self, root: Path) -> tuple[str, dict[str, str]]: ...

    def load_template(self, name: str) -> str: ...

    def build_python_release(
        self,
        root: Path,
        *,
        tag: str,
        out_dir: Path,
        notes_out: Path,
        repo: str = "e0da/tau",
    ) -> tuple[Path, Path]: ...
