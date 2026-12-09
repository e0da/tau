"""Resource-oriented release actions (`release.plan`, `release.formula`, `release.build`)."""

from __future__ import annotations

import hashlib
import tomllib
from pathlib import Path
from typing import cast

from tau.contracts.release import ReleaseBuild, ReleaseGit
from tau.domain.homebrew import FormulaSpec, collect_lock_resources, render_python_formula
from tau.domain.release import SemVer, compute_next_version, parse_commit, render_release_notes


def plan(
    git: ReleaseGit,
    root: Path,
    package: str,
    *,
    path: str = ".",
    for_tag: str | None = None,
) -> str:
    """Compute next SemVer and render release notes."""
    latest = git.latest_package_tag(root, package, exclude_tag=for_tag)
    since_tag, current_ver = (latest[0], SemVer.parse(latest[1])) if latest else (None, None)
    raw_commits = git.commits_since(root, since_tag, path)
    commits = [c for subj, body in raw_commits if (c := parse_commit(subj, body)) is not None]
    if for_tag is not None:
        ver_str = for_tag.removeprefix(f"{package}/")
        next_ver = SemVer.parse(ver_str)
        _, bump = compute_next_version(current_ver, commits)
    else:
        next_ver, bump = compute_next_version(current_ver, commits)
    return render_release_notes(package, next_ver, bump, commits)


def formula(
    builder: ReleaseBuild,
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
    description, _ = builder.load_pyproject_scripts(root)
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
        formula_template=builder.load_template("homebrew_formula.rb.tmpl"),
        resource_template=builder.load_template("homebrew_resource.rb.tmpl"),
    )


def build(
    builder: ReleaseBuild,
    root: Path,
    *,
    tag: str,
    out_dir: Path,
    notes_out: Path,
    repo: str = "e0da/tau",
) -> tuple[Path, Path]:
    """Build wheel/sdist, Homebrew formula, and release notes for a tag."""
    return builder.build_python_release(
        root,
        tag=tag,
        out_dir=out_dir,
        notes_out=notes_out,
        repo=repo,
    )
