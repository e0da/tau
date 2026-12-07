"""Build Python release artifacts (wheel, sdist, Homebrew formula) for a package tag."""

from __future__ import annotations

import hashlib
import subprocess
import tomllib
from pathlib import Path
from typing import cast

from tau_gov.adapters.templates import load_template
from tau_gov.domain.homebrew import FormulaSpec, collect_lock_resources, render_python_formula


def render_formula_for_sdist(
    *,
    root: Path,
    package: str,
    tag: str,
    sdist_path: Path,
    repo: str = "e0da/tau",
) -> str:
    """Render a Homebrew Python formula from uv.lock, pyproject.toml, and a built sdist."""
    sdist_sha = hashlib.sha256(sdist_path.read_bytes()).hexdigest()
    lock_data = cast(
        dict[str, object], tomllib.loads((root / "py" / "uv.lock").read_text(encoding="utf-8"))
    )
    pyproject = cast(
        dict[str, object],
        tomllib.loads((root / "py" / "packages" / package / "pyproject.toml").read_text("utf-8")),
    )
    project = cast(dict[str, object], pyproject.get("project", {}))
    description = str(project.get("description", f"{package} CLI"))
    spec = FormulaSpec(
        package=package,
        description=description,
        homepage=f"https://github.com/{repo}",
        license_id="MIT",
        sdist_url=f"https://github.com/{repo}/releases/download/{tag}/{sdist_path.name}",
        sdist_sha256=sdist_sha,
    )
    resources = collect_lock_resources(lock_data, package)
    return render_python_formula(
        spec,
        resources,
        formula_template=load_template("homebrew_formula.rb.tmpl"),
        resource_template=load_template("homebrew_resource.rb.tmpl"),
    )


def build_release_artifacts(
    *,
    root: Path,
    tag: str,
    out_dir: Path,
    repo: str = "e0da/tau",
) -> tuple[str, Path]:
    """Build wheel, sdist, and Homebrew formula into out_dir for a `<pkg>/vX.Y.Z` tag."""
    if "/v" not in tag:
        raise ValueError(f"Expected package release tag '<pkg>/vX.Y.Z', got: {tag!r}")
    pkg = tag.split("/v", maxsplit=1)[0]
    pkg_dir = root / "py" / "packages" / pkg
    if not pkg_dir.is_dir():
        raise FileNotFoundError(f"Unsupported or missing package dir: {pkg_dir}")

    out_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "uv",
            "--directory",
            str(root / "py"),
            "build",
            "--package",
            pkg,
            "--out-dir",
            str(out_dir),
        ],
        check=True,
    )
    sdists = sorted(out_dir.glob("*.tar.gz"))
    if not sdists:
        raise FileNotFoundError(f"No sdist tarball produced in {out_dir}")
    formula = render_formula_for_sdist(
        root=root,
        package=pkg,
        tag=tag,
        sdist_path=sdists[0],
        repo=repo,
    )
    (out_dir / f"{pkg}.rb").write_text(formula, encoding="utf-8")
    return pkg, pkg_dir
