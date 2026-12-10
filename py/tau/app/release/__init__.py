"""Releases (`release.plan`, `release.build`) and their Homebrew formula (`release.formula`)."""

from __future__ import annotations

from pathlib import Path

from tau.adapters.git_release import commits_since, latest_package_tag
from tau.adapters.release_build import build_python_release
from tau.adapters.release_build import load_pyproject_scripts as load_pyproject_scripts
from tau.adapters.templates import load_template as load_template
from tau.domain.homebrew import FormulaSpec as FormulaSpec
from tau.domain.homebrew import collect_lock_resources as collect_lock_resources
from tau.domain.homebrew import render_python_formula as render_python_formula
from tau.domain.release import SemVer, compute_next_version, render_release_notes


def plan(
    root: Path,
    package: str,
    *,
    path: str = ".",
    for_tag: str | None = None,
) -> str:
    """Compute next SemVer and render release notes."""
    latest = latest_package_tag(root, package, exclude_tag=for_tag)
    since_tag, current_ver = (latest[0], latest[1]) if latest else (None, None)
    commits = commits_since(root, since_tag, path)
    if for_tag is not None:
        ver_str = for_tag.removeprefix(f"{package}/")
        next_ver = SemVer.parse(ver_str)
        _, bump = compute_next_version(current_ver, commits)
    else:
        next_ver, bump = compute_next_version(current_ver, commits)
    return render_release_notes(package, next_ver, bump, commits)


def build(
    root: Path,
    *,
    tag: str,
    out_dir: Path,
    notes_out: Path,
    repo: str = "e0da/tau",
) -> tuple[Path, Path]:
    """Build wheel/sdist, Homebrew formula, and release notes for a tag."""
    return build_python_release(
        root,
        tag=tag,
        out_dir=out_dir,
        notes_out=notes_out,
        repo=repo,
    )
