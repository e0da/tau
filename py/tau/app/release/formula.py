"""`release.formula`: the Homebrew formula a release publishes."""

from __future__ import annotations

import hashlib
import tomllib
from pathlib import Path
from typing import cast

from tau.adapters.release_build import load_pyproject_scripts
from tau.adapters.templates import load_template
from tau.domain.homebrew import FormulaSpec, collect_lock_resources, render_python_formula


def render(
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
