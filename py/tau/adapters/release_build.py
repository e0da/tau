"""Outbound adapter for building flat py/tau release artifacts, Homebrew formula, and notes."""

from __future__ import annotations

import hashlib
import subprocess
import tomllib
from pathlib import Path
from typing import cast

from tau.adapters.git_release import commits_since, latest_package_tag
from tau.adapters.templates import load_template
from tau.domain.homebrew import FormulaSpec, collect_lock_resources, render_python_formula
from tau.domain.release import compute_next_version, parse_release_tag, render_release_notes


def load_pyproject_scripts(root: Path) -> tuple[str, dict[str, str]]:
    """Load [project] description and [project.scripts] from flat py/pyproject.toml."""
    pyproject = cast(
        dict[str, object],
        tomllib.loads((root / "py" / "pyproject.toml").read_text(encoding="utf-8")),
    )
    project = cast(dict[str, object], pyproject.get("project", {}))
    description = str(project.get("description", "tau CLI"))
    raw_scripts = cast(dict[str, object], project.get("scripts", {}))
    scripts = {str(k): str(v) for k, v in raw_scripts.items()}
    return description, scripts


def build_python_release(
    root: Path,
    *,
    tag: str,
    out_dir: Path,
    notes_out: Path,
    repo: str = "e0da/tau",
) -> tuple[Path, Path]:
    """Build wheel/sdist, render Homebrew formula, and write release notes for a CLI tag."""
    cli_name, target_ver = parse_release_tag(tag)
    description, scripts = load_pyproject_scripts(root)
    if cli_name not in scripts:
        available = ", ".join(sorted(scripts))
        raise ValueError(f"Unknown CLI target {cli_name!r}; exposed scripts: {available}")

    resolved_out = out_dir if out_dir.is_absolute() else root / out_dir
    resolved_out.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["uv", "--directory", str(root / "py"), "build", "--out-dir", str(resolved_out)],
        cwd=root,
        check=True,
    )
    sdists = sorted(resolved_out.glob("*.tar.gz"))
    if not sdists:
        raise FileNotFoundError(f"No sdist tarball found in {resolved_out}")
    sdist_path = sdists[0]
    sdist_sha = hashlib.sha256(sdist_path.read_bytes()).hexdigest()

    lock_data = cast(
        dict[str, object],
        tomllib.loads((root / "py" / "uv.lock").read_text(encoding="utf-8")),
    )
    spec = FormulaSpec(
        package=cli_name,
        description=description,
        homepage=f"https://github.com/{repo}",
        license_id="MIT",
        sdist_url=f"https://github.com/{repo}/releases/download/{tag}/{sdist_path.name}",
        sdist_sha256=sdist_sha,
    )
    resources = collect_lock_resources(lock_data, "tau")
    rendered_formula = render_python_formula(
        spec,
        resources,
        formula_template=load_template("homebrew_formula.rb.tmpl"),
        resource_template=load_template("homebrew_resource.rb.tmpl"),
    )
    formula_path = resolved_out / f"{cli_name}.rb"
    formula_path.write_text(rendered_formula, encoding="utf-8")

    latest = latest_package_tag(root, cli_name, exclude_tag=tag)
    since_tag, current_ver = (latest[0], latest[1]) if latest else (None, None)
    commits = commits_since(root, since_tag, "py/tau")
    _, bump = compute_next_version(current_ver, commits)
    rendered_notes = render_release_notes(cli_name, target_ver, bump, commits)
    resolved_notes = notes_out if notes_out.is_absolute() else root / notes_out
    resolved_notes.parent.mkdir(parents=True, exist_ok=True)
    resolved_notes.write_text(rendered_notes, encoding="utf-8")
    return formula_path, resolved_notes


class ReleaseBuildPort:
    """Filesystem/uv-backed implementation of the ReleaseBuild contract port."""

    def load_pyproject_scripts(self, root: Path) -> tuple[str, dict[str, str]]:
        return load_pyproject_scripts(root)

    def load_template(self, name: str) -> str:
        return load_template(name)

    def build_python_release(
        self,
        root: Path,
        *,
        tag: str,
        out_dir: Path,
        notes_out: Path,
        repo: str = "e0da/tau",
    ) -> tuple[Path, Path]:
        return build_python_release(root, tag=tag, out_dir=out_dir, notes_out=notes_out, repo=repo)
