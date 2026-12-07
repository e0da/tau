"""Resource-oriented release actions (`release.plan`, `release.formula`, `release.build`)."""

from __future__ import annotations

import hashlib
import tomllib
from pathlib import Path
from typing import cast

from tau.adapters.git_release import commits_since, latest_package_tag
from tau.adapters.release_build import build_python_release, load_pyproject_scripts
from tau.adapters.templates import load_template
from tau.domain.homebrew import FormulaSpec, collect_lock_resources, render_python_formula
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


def formula(
    root: Path,
    package: str,
    *,
    tag: str,
    sdist: str,
    repo: str = "e0da/tau",
) -> str:
    """Render a Homebrew Python formula from uv.lock and an sdist archive."""
    raw_sdist = Path(sdist)
    sdist_path = raw_sdist if raw_sdist.is_absolute() else root / raw_sdist
    sdist_sha = hashlib.sha256(sdist_path.read_bytes()).hexdigest()
    lock_data = cast(
        dict[str, object], tomllib.loads((root / "py" / "uv.lock").read_text(encoding="utf-8"))
    )
    description, _ = load_pyproject_scripts(root)
    spec = FormulaSpec(
        package=package,
        description=description,
        homepage=f"https://github.com/{repo}",
        license_id="MIT",
        sdist_url=f"https://github.com/{repo}/releases/download/{tag}/{sdist_path.name}",
        sdist_sha256=sdist_sha,
    )
    resources = collect_lock_resources(lock_data, "tau")
    return render_python_formula(
        spec,
        resources,
        formula_template=load_template("homebrew_formula.rb.tmpl"),
        resource_template=load_template("homebrew_resource.rb.tmpl"),
    )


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
