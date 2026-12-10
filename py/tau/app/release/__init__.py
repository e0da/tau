"""Releases (`release.plan`, `release.build`) and their Homebrew formula (`release.formula`)."""

from __future__ import annotations

from pathlib import Path

from tau.adapters.release_build import build_python_release
from tau.adapters.release_build import load_pyproject_scripts as load_pyproject_scripts
from tau.adapters.templates import load_template as load_template
from tau.contracts.git import Git
from tau.domain.homebrew import FormulaSpec as FormulaSpec
from tau.domain.homebrew import collect_lock_resources as collect_lock_resources
from tau.domain.homebrew import render_python_formula as render_python_formula
from tau.domain.release import (
    SemVer,
    compute_next_version,
    latest_tag,
    parse_commit,
    parse_release_tag,
    render_release_notes,
)


def plan(package: str, *, path: str = ".", for_tag: str | None = None, git: Git) -> str:
    """Compute next SemVer and render release notes."""
    latest = latest_tag(git.tags(f"{package}/v*"), package, exclude=for_tag)
    since_tag, current_ver = (latest[0], latest[1]) if latest else (None, None)
    commits = [
        entry
        for commit in git.log(path, since=since_tag)
        if (entry := parse_commit(commit.subject, commit.body))
    ]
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
    git: Git,
) -> tuple[Path, Path]:
    """Build wheel/sdist, Homebrew formula, and release notes for a tag."""
    cli_name, _ = parse_release_tag(tag)
    return build_python_release(
        root,
        tag=tag,
        out_dir=out_dir,
        notes_out=notes_out,
        notes=plan(cli_name, path="py/tau", for_tag=tag, git=git),
        repo=repo,
    )
