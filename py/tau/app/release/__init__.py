"""Releases (`release.plan`, `release.build`) and their Homebrew formula (`release.formula`)."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from tau.adapters.release_build import build_python_release
from tau.adapters.release_build import load_pyproject_scripts as load_pyproject_scripts
from tau.adapters.templates import load_template as load_template
from tau.contracts.git import Git
from tau.domain.homebrew import FormulaSpec as FormulaSpec
from tau.domain.homebrew import collect_lock_resources as collect_lock_resources
from tau.domain.homebrew import render_python_formula as render_python_formula
from tau.domain.release import (
    ReleasePlan,
    check_tag_monotonic,
    compute_release_plan,
    latest_tag,
    parse_commit,
    parse_release_tag,
    validate_release_target,
)


def get(package: str, *, path: str = ".", for_tag: str | None = None, git: Git) -> ReleasePlan:
    """Compute structured next SemVer, tag, bump, and release notes."""
    tags = git.tags(f"{package}/v*")
    latest = latest_tag(tags, package, exclude=for_tag)
    since_tag = latest[0] if latest else None
    commits = [
        entry
        for commit in git.log(path, since=since_tag)
        if (entry := parse_commit(commit.subject, commit.body))
    ]
    return compute_release_plan(package, tags, commits, for_tag=for_tag)


def plan(package: str, *, path: str = ".", for_tag: str | None = None, git: Git) -> str:
    """Compute next SemVer and render release notes."""
    return get(package, path=path, for_tag=for_tag, git=git).notes


def check(root: Path, package: str, tag: str, existing_tags: Iterable[str]) -> None:
    """Validate that `package` is an exposed CLI script and `tag` is strictly monotonic."""
    _, scripts = load_pyproject_scripts(root)
    validate_release_target(package, scripts.keys())
    check_tag_monotonic(tag, existing_tags)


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
